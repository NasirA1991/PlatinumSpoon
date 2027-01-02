import sys
import os
import time
import threading
import re
import subprocess
import json
import logging
import logging.handlers
import math
import tempfile
import contextlib
import shutil
import html
import uuid
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path
from collections import deque
from packaged_tls import configure_packaged_tls
configure_packaged_tls()

# Existing SilverSpoon users keep their queue/settings after the rename: copy
# the legacy files once when the new-location file does not exist yet.
_LEGACY_STATE = (
    ("~/.silverspoon_settings.json", "~/.platinumspoon_settings.json"),
    ("~/.silverspoon_history.json", "~/.platinumspoon_history.json"),
    ("~/.silverspoon_offpeak_report.jsonl", "~/.platinumspoon_offpeak_report.jsonl"),
)


def _migrate_legacy_state():
    for old, new in _LEGACY_STATE:
        old_path, new_path = os.path.expanduser(old), os.path.expanduser(new)
        if os.path.exists(old_path) and not os.path.exists(new_path):
            try:
                shutil.copy2(old_path, new_path)
            except OSError:
                pass


_migrate_legacy_state()

LOG_PATH = os.path.expanduser("~/.platinumspoon.log")
# Rotate so the log can't grow without bound: 1 MB per file, 5 backups
# (.platinumspoon.log.1 ... .5). delay=True avoids creating an empty log.
logging.basicConfig(
    handlers=[logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=1_000_000, backupCount=5,
        encoding='utf-8', delay=True)],
    level=logging.ERROR,
    format='%(asctime)s - %(levelname)s - %(message)s'
)

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QTextEdit, QTreeWidget,
    QTreeWidgetItem, QHeaderView, QFileDialog, QAbstractItemView,
    QCheckBox, QDialog, QFormLayout, QSpinBox, QDialogButtonBox,
    QMessageBox, QInputDialog, QSplashScreen, QMenu, QStyledItemDelegate,
    QComboBox, QFrame, QGridLayout, QProgressBar, QSizePolicy,
    QDateEdit, QRadioButton, QButtonGroup, QGroupBox, QSplitter,
    QSystemTrayIcon, QTabWidget, QTextBrowser, QProgressDialog
)
from PyQt6.QtGui import (
    QAction, QActionGroup, QDesktopServices, QIcon, QPixmap, QColor, QBrush, 
    QKeySequence, QPalette, QPainter, QLinearGradient, QPen, QFont,
    QPainterPath, QShortcut, QTextCursor
)
from PyQt6.QtCore import (
    Qt, QTimer, QUrl, QEvent, QRectF, QSize, QPointF, QDate, pyqtSignal,
    QLockFile, QByteArray, QThread, QStandardPaths, QProcess, QProcessEnvironment,
)
from archive_checks_ui import (check_selection, snapshot, record_verification,
                               refresh_badges, report_verification)
from archive_verification import (Outcome, QueuedFile, VolumeInput, analyze_filenames,
                                  verify_archive_files)
from theme_styles import (
    DARK_THEME_QSS, LIGHT_THEME_QSS,
    NAVY_THEME_QSS, COFFEE_THEME_QSS, PLUM_THEME_QSS,
    NORD_THEME_QSS, PINE_THEME_QSS, LINEN_THEME_QSS,
)

class LiveSpeedGraph(QWidget):
    def __init__(self, max_points=30, parent=None, *, speed_label=None):
        self.speed_label = speed_label
        super().__init__(parent)
        self.history = deque([0.0] * max_points, maxlen=max_points)
        self.setFixedHeight(34)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)

    def add_sample(self, speed_mb):
        self.history.append(float(speed_mb))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = self.rect()
        w = float(rect.width())
        h = float(rect.height())

        if w <= 0 or h <= 0:
            return

        window_bg = self.palette().color(QPalette.ColorRole.Window)
        is_dark = window_bg.lightness() < 128

        # Draw subtle frame background
        bg_col = QColor(10, 12, 16, 160) if is_dark else QColor(241, 245, 249, 160)
        border_col = QColor(34, 39, 49, 140) if is_dark else QColor(203, 213, 225, 140)
        painter.setPen(QPen(border_col, 1))
        painter.setBrush(QBrush(bg_col))
        painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 2, 2)

        data = list(self.history)
        n = len(data)
        if n < 2:
            return

        max_val = max(data)
        if max_val <= 0.05:
            max_val = 1.0  # baseline scale
        else:
            max_val = max_val * 1.25  # 25% headroom

        top_padding = 4.0
        bottom_padding = 4.0
        draw_h = h - top_padding - bottom_padding

        step_x = (w - 2.0) / (n - 1)
        points = []
        for i, val in enumerate(data):
            px = 1.0 + i * step_x
            ratio = min(1.0, max(0.0, val / max_val))
            py = (h - bottom_padding) - (ratio * draw_h)
            points.append(QPointF(px, py))

        # Filled area underneath the graph line
        fill_path = QPainterPath()
        fill_path.moveTo(points[0].x(), h - 1.0)
        for pt in points:
            fill_path.lineTo(pt)
        fill_path.lineTo(points[-1].x(), h - 1.0)
        fill_path.closeSubpath()

        grad = QLinearGradient(0, 0, 0, h)
        line_color = (self.speed_label.palette().color(QPalette.ColorRole.WindowText)
                      if self.speed_label is not None else QColor("#3fb950" if is_dark else "#1a7f37"))
        line_color.setAlpha(75 if is_dark else 60)
        grad.setColorAt(0.0, line_color)
        line_color.setAlpha(5)
        grad.setColorAt(1.0, line_color)
        line_color.setAlpha(230)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(grad))
        painter.drawPath(fill_path)

        # Line on top
        line_path = QPainterPath()
        line_path.moveTo(points[0])
        for pt in points[1:]:
            line_path.lineTo(pt)

        painter.setPen(QPen(line_color, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(line_path)


class ScheduleDot(QWidget):
    """Alt C — mini clock icon (20px). Hidden when disabled, hover shows
    the full schedule. Hands point to the window's start time so the icon
    itself is informational at a glance with a crisp, high-visibility outline."""

    clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(20, 20)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._armed_text = ""
        self._window_active = False
        self._start_hhmm = ""  # "HH:mm" 24h for hand angles

    def set_state(self, text: str, window_active: bool = False, start_hhmm: str = ""):
        self._armed_text = text or ""
        self._window_active = bool(window_active)
        self._start_hhmm = str(start_hhmm or "")
        armed = bool(self._armed_text)
        self.setVisible(armed)
        if armed:
            # Multi-line hover: schedule is the hero, state + action underneath
            state_line = "Window open • downloading" if self._window_active else "Waiting for window"
            tip = f"{self._armed_text}\n{state_line}\nClick to edit schedule"
            self.setToolTip(tip)
        else:
            self.setToolTip("")
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def paintEvent(self, event):
        if not self._armed_text:
            return
        import math
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        window_bg = self.palette().color(QPalette.ColorRole.Window)
        is_dark = window_bg.lightness() < 128
        rect = self.rect()
        cx = rect.width() / 2.0
        cy = rect.height() / 2.0

        # Outer subtle halo
        halo_col = QColor(63, 185, 80, 35) if self._window_active else QColor(88, 166, 255, 30)
        if not is_dark:
            halo_col = QColor(26, 127, 55, 25) if self._window_active else QColor(9, 105, 218, 20)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(halo_col))
        painter.drawEllipse(QRectF(cx - 9.5, cy - 9.5, 19, 19))

        # Distinct high-contrast outer bezel/outline
        r = 7.2  # dial radius
        face_fill = QColor(13, 17, 23) if is_dark else QColor(255, 255, 255)
        if self._window_active:
            bezel_color = QColor(63, 185, 80) if is_dark else QColor(26, 127, 55)
        else:
            bezel_color = QColor(88, 166, 255) if is_dark else QColor(9, 105, 218)

        painter.setBrush(QBrush(face_fill))
        bezel_pen = QPen(bezel_color, 1.6)
        painter.setPen(bezel_pen)
        painter.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

        # Ticks at 12/3/6/9 — high-contrast crisp marks
        tick_col = QColor(139, 148, 158, 200) if is_dark else QColor(101, 109, 118, 190)
        painter.setPen(QPen(tick_col, 1))
        # 12 o'clock
        painter.drawLine(QPointF(cx, cy - r + 1.2), QPointF(cx, cy - r + 3.0))
        # 3
        painter.drawLine(QPointF(cx + r - 1.2, cy), QPointF(cx + r - 3.0, cy))
        # 6
        painter.drawLine(QPointF(cx, cy + r - 1.2), QPointF(cx, cy + r - 3.0))
        # 9
        painter.drawLine(QPointF(cx - r + 1.2, cy), QPointF(cx - r + 3.0, cy))

        # Resolve hand angles from start time; fallback to 10:10 (readable V)
        try:
            hh_s, mm_s = self._start_hhmm.split(":")
            hh, mm = int(hh_s), int(mm_s)
        except Exception:
            hh, mm = 10, 10
            if self._start_hhmm == "" and self._armed_text:
                pass
        hh = max(0, min(23, hh))
        mm = max(0, min(59, mm))
        minute_angle_deg = mm * 6.0  # 0 at 12, clockwise
        hour_angle_deg = (hh % 12) * 30.0 + mm * 0.5

        def polar(angle_deg, length):
            a = math.radians(angle_deg)
            return cx + math.sin(a) * length, cy - math.cos(a) * length

        hand_col = QColor(240, 246, 252) if is_dark else QColor(31, 35, 40)
        hand_active = QColor(63, 185, 80) if is_dark else QColor(26, 127, 55)

        # Hour hand — bold, shorter
        hx, hy = polar(hour_angle_deg, 3.8)
        _pen = QPen(hand_active if self._window_active else hand_col, 1.6)
        _pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(_pen)
        painter.drawLine(QPointF(cx, cy), QPointF(hx, hy))

        # Minute hand — longer, crisp
        mx, my = polar(minute_angle_deg, 5.2)
        m_col = hand_col if not self._window_active else (QColor(180, 240, 195) if is_dark else QColor(35, 90, 45))
        _pen2 = QPen(m_col, 1.2)
        _pen2.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(_pen2)
        painter.drawLine(QPointF(cx, cy), QPointF(mx, my))

        # Center pin
        pin_fill = hand_active if self._window_active else bezel_color
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(pin_fill))
        painter.drawEllipse(QRectF(cx - 1.3, cy - 1.3, 2.6, 2.6))
        if is_dark:
            painter.setBrush(QBrush(QColor(255, 255, 255, 120)))
            painter.drawEllipse(QRectF(cx - 0.6, cy - 0.8, 1.0, 1.0))


SIZE_UNIT_CHOICES = ("Auto", "KB", "MB", "GB", "TB")
_SIZE_FACTORS = {"KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}
ADDED_COL = 7
SOURCE_COL = 8


def format_size_pair(done_bytes, total_bytes, unit="MB"):
    """'done / total UNIT' for the Size column, or '-' when the total is unknown.
    unit is one of SIZE_UNIT_CHOICES; 'Auto' picks the unit from the total."""
    if total_bytes <= 0:
        return "-"
    if unit not in _SIZE_FACTORS:
        unit = "KB"
        for name in ("TB", "GB", "MB"):
            if total_bytes >= _SIZE_FACTORS[name]:
                unit = name
                break
    f = _SIZE_FACTORS[unit]
    dec = 2 if unit in ("GB", "TB") else 1
    return f"{done_bytes / f:.{dec}f} / {total_bytes / f:.{dec}f} {unit}"


def format_byte_total(value):
    """Human-readable lifetime total, e.g. '1.24 TB'."""
    try:
        value = max(0, int(value or 0))
    except (TypeError, ValueError):
        value = 0
    if value < _SIZE_FACTORS["KB"]:
        return f"{value} B"
    for unit in ("TB", "GB", "MB", "KB"):
        factor = _SIZE_FACTORS[unit]
        if value >= factor or unit == "KB":
            return f"{value / factor:.2f} {unit}"
    return f"{value} B"


BATCH_PATH_ROLE = Qt.ItemDataRole.UserRole + 1


class BatchItem(QTreeWidgetItem):
    """Top-level (parent) row. Sorts by its added timestamp when the Added
    column is the sort column; child rows carry no date and keep their order."""
    def __lt__(self, other):
        tree = self.treeWidget()
        if tree is not None and tree.sortColumn() == ADDED_COL:
            a = self.data(ADDED_COL, Qt.ItemDataRole.UserRole) or 0.0
            b = other.data(ADDED_COL, Qt.ItemDataRole.UserRole) or 0.0
            return a < b
        return super().__lt__(other)


class ReorderableTreeWidget(QTreeWidget):
    """Queue tree with safe internal drag-and-drop reordering.

    Batch folders may only move among top-level rows, and task rows may only
    move inside their own batch. This keeps the task-to-folder relationship
    (and therefore save paths and extraction groups) intact.
    """

    order_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDropIndicatorShown(True)

    def dragMoveEvent(self, event):
        selected = self.selectedItems()
        target = self.itemAt(event.position().toPoint())
        if not selected:
            event.ignore()
            return

        dragging_batches = any(item.parent() is None for item in selected)
        if dragging_batches:
            # Moving a folder: stay at top level and never drop onto a row.
            if (
                any(item.parent() is not None for item in selected)
                or (target is not None and target.parent() is not None)
                or self.dropIndicatorPosition()
                == QAbstractItemView.DropIndicatorPosition.OnItem
            ):
                event.ignore()
                return
        else:
            # Moving tasks: stay inside the same batch folder.
            parent = selected[0].parent()
            if (
                parent is None
                or any(item.parent() is not parent for item in selected)
                or target is None
                or target.parent() is not parent
                or self.dropIndicatorPosition()
                == QAbstractItemView.DropIndicatorPosition.OnItem
            ):
                event.ignore()
                return
        super().dragMoveEvent(event)

    def dropEvent(self, event):
        if not self.dragEnabled():
            event.ignore()
            return
        super().dropEvent(event)
        self.order_changed.emit()


# Keep the percentage legible on both sides of the moving fill boundary.
# Each pair gives the dark-theme and light-theme fill respectively.
_PROGRESS_BORDERS = ("#8295ad", "#59677a")
_PROGRESS_FILLS = {
    "extract": ("#b9a0ff", "#6532b5"),
    "error": ("#b0bdcf", "#48586c"),
    "done": ("#86efac", "#146434"),
    "batch_done": ("#53c487", "#16532d"),
    "active": ("#67e8f9", "#026076"),
    "batch_active": ("#81afff", "#204b9c"),
}


class ModernTaskDelegate(QStyledItemDelegate):
    def __init__(self, parent=None):
        super().__init__(parent)

    def paint(self, painter: QPainter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        item = self.parent().itemFromIndex(index)
        col = index.column()
        rect = option.rect

        # Retrieve task progress and status data
        progress = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        status = item.data(1, Qt.ItemDataRole.UserRole) if item else ""
        if status is None:
            status = item.text(2) if item else ""

        # Column 0: Clean native render (no background tinting for maximum text clarity)
        if col == 0:
            pass

        # Column 2: Status Tag (Crisp subtle border, minimal rounding, theme-aware contrast)
        elif col == 2:
            status_text = item.text(2) if item else ""
            if status_text:
                is_error = "Error" in status_text or status_text == "Contains Errors" or status_text == "CAPTCHA Timeout"
                is_done = status_text.removesuffix(" ✓") in ("Completed", "Extracted")
                is_active = status_text in ("Downloading", "Active", "Verifying...", "Extracting...", "Solving CAPTCHA...", "Waiting for you to solve CAPTCHA", "Starting...")
                is_paused = status_text in ("Paused", "Pausing...", "Cancelled", "Extract Cancelled")

                # Detect if the app is currently running in dark or light mode based on window palette
                window_bg = option.palette.color(QPalette.ColorRole.Window)
                is_dark = window_bg.lightness() < 128

                if is_dark:
                    if is_error:
                        bg_color = QColor(239, 68, 68, 30)
                        border_color = QColor(239, 68, 68, 140)
                        text_color = QColor(252, 165, 165)
                    elif is_done:
                        bg_color = QColor(34, 197, 94, 25)
                        border_color = QColor(34, 197, 94, 140)
                        text_color = QColor(134, 239, 172)
                    elif is_active:
                        bg_color = QColor(14, 165, 233, 25)
                        border_color = QColor(14, 165, 233, 140)
                        text_color = QColor(125, 211, 252)
                    elif is_paused:
                        bg_color = QColor(234, 179, 8, 20)
                        border_color = QColor(234, 179, 8, 120)
                        text_color = QColor(253, 224, 71)
                    else:
                        bg_color = QColor(100, 116, 139, 20)
                        border_color = QColor(100, 116, 139, 80)
                        text_color = QColor(203, 213, 225)
                else:
                    # Light mode high-contrast text and solid legible backgrounds
                    if is_error:
                        bg_color = QColor(254, 242, 242)
                        border_color = QColor(248, 113, 113)
                        text_color = QColor(153, 27, 27)
                    elif is_done:
                        bg_color = QColor(240, 253, 244)
                        border_color = QColor(74, 222, 128)
                        text_color = QColor(22, 101, 52)
                    elif is_active:
                        bg_color = QColor(240, 249, 255)
                        border_color = QColor(56, 189, 248)
                        text_color = QColor(7, 89, 133)
                    elif is_paused:
                        bg_color = QColor(254, 252, 232)
                        border_color = QColor(250, 204, 21)
                        text_color = QColor(133, 77, 14)
                    else:
                        bg_color = QColor(248, 250, 252)
                        border_color = QColor(203, 213, 225)
                        text_color = QColor(51, 65, 85)

                tag_height = 18
                tag_y = rect.y() + (rect.height() - tag_height) / 2
                
                # Measure text width
                font = painter.font()
                font.setPointSize(9)
                font.setBold(True)
                painter.setFont(font)
                metrics = painter.fontMetrics()
                text_w = metrics.horizontalAdvance(status_text)

                # Clamp the pill to the column so it never overflows into the
                # next column; elide the label (e.g. "Solving CAPTCHA...") if it
                # doesn't fit the available width.
                max_tag_w = max(24, rect.width() - 6)
                tag_w = min(text_w + 12, max_tag_w)
                tag_rect = QRectF(rect.x() + 2, tag_y, tag_w, tag_height)

                painter.setBrush(QBrush(bg_color))
                painter.setPen(QPen(border_color, 1))
                painter.drawRoundedRect(tag_rect, 2, 2)

                elided = metrics.elidedText(
                    status_text, Qt.TextElideMode.ElideRight, int(tag_w) - 8)
                painter.setPen(text_color)
                painter.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, elided)
                painter.restore()
                return

        # Column 3: Progress Bar (Linear precision bar)
        elif col == 3:
            if progress is not None and isinstance(progress, (int, float)):
                bar_h = 14
                bar_y = rect.y() + (rect.height() - bar_h) / 2
                bar_w = rect.width() - 8
                bar_rect = QRectF(rect.x() + 4, bar_y, bar_w, bar_h)
                is_dark = option.palette.color(QPalette.ColorRole.Window).lightness() < 128
                trough_color = QColor("#1c222c" if is_dark else "#e2e8f0")
                trough_border = QColor(_PROGRESS_BORDERS[0 if is_dark else 1])

                painter.setPen(QPen(trough_border, 1))
                painter.setBrush(QBrush(trough_color))
                painter.drawRoundedRect(bar_rect, 2, 2)

                # Active progress fill
                fill_w = max(0, bar_w * (min(100.0, max(0.0, float(progress))) / 100.0))
                if fill_w > 0:
                    fill_rect = QRectF(rect.x() + 4, bar_y, fill_w, bar_h)
                    
                    if status == "Extracting...":
                        state = "extract"
                    elif "Error" in status:
                        state = "error"
                    else:
                        state = "done" if status in ("Completed", "Extracted", "Extract Cancelled") else "active"
                        if item.parent() is None:
                            state = "batch_" + state
                    fill_color = _PROGRESS_FILLS[state][0 if is_dark else 1]
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QBrush(QColor(fill_color)))
                    painter.drawRoundedRect(fill_rect, 2, 2)

                # Progress text
                if status == "Extracting...":
                    # 0 until the extractor reports (WinRAR never does).
                    prog_str = f"{progress:.1f}%" if progress > 0 else "Extracting..."
                else:
                    prog_str = f"{progress:.1f}%" if status not in ("Extracted", "Extract Error") else "--"
                font = painter.font()
                font.setPointSize(8)
                font.setBold(True)
                painter.setFont(font)
                
                # Clip each text pass to its background, even at 50%.
                for left, width, light_text in ((0, fill_w, not is_dark),
                                                (fill_w, bar_w - fill_w, is_dark)):
                    if width <= 0:
                        continue
                    painter.save()
                    painter.setClipRect(QRectF(bar_rect.x() + left, bar_y, width, bar_h),
                                        Qt.ClipOperation.IntersectClip)
                    painter.setPen(QColor("#ffffff" if light_text else "#0f172a"))
                    painter.drawText(bar_rect, Qt.AlignmentFlag.AlignCenter, prog_str)
                    painter.restore()
                painter.restore()
                return

        painter.restore()
        super().paint(painter, option, index)

ProgressBarDelegate = ModernTaskDelegate

from curl_cffi import requests as curl_requests
from cf_turnstile import TurnstileSolver, browser_status
from browser_health import report as browser_health_report
from PyQt6.QtCore import QMetaObject, Q_ARG
from update_logic import UpdateCheckerThread, extract_verified_update
import datetime as _dt
import scheduler as offpeak
import queue_filters
from queue_manager import QueueManager
from ui_style import button_style
from providers import filename_from_link, filename_from_content_disposition
from providers import source_label, direct_error_hint, needs_form_resolution
from host_providers import (
    FileUnavailable, OperationCancelled, ProviderError, ProviderTimeout,
    ResolutionKind, TransferMode, TransientProviderError, UnsupportedLink,
    WorkerContext, default_registry, ensure_declared_mode,
)
from host_providers.browser_adapter import request_with_safe_redirects
import dlc as dlc_mod
import linkfiles
from stepwise import StepRunner, find_unrar
from paste_page import PasteScanError, is_paste_url, scan_paste
import user_stats
from extraction import list_archive, is_extracted, run_with_progress, ExtractionCancelled
from transfer import (
    open_destination, require_destination, DestinationChanged,
    file_stamp, reserve_destination, removal_plan, diagnostic_text,
    redact_sensitive_text, response_plan, session_response_plan,
    encoded_body, check_size, staged_replacement, write_staged_chunk,
)
from segmented import (
    BandwidthLimiter,
    SegmentedDownload, probe as probe_ranges, probe as _default_probe_ranges,
    probe_metadata, state_path as segment_state_path,
    MIN_SEGMENT, RangeIgnored, content_range_total, parse_content_range,
)
from remote_validator import (
    RemoteFileChanged, bind_or_verify, get_header, if_range_value,
    load_transfer_meta, meta_path as transfer_meta_path, parse_strong_etag,
    remove_owned_meta, response_final_url, save_transfer_meta, source_id, target_id,
)

CURRENT_VERSION = "v1.9.0"
# Release builds replace this assignment only for a validated prerelease tag.
APP_VERSION = CURRENT_VERSION
GITHUB_REPO = "NasirA1991/PlatinumSpoon"

def get_settings_path():
    return os.path.expanduser("~/.platinumspoon_settings.json")

def get_stats_path():
    return os.path.expanduser("~/.platinumspoon_stats.json")

def download_directory(value=""):
    if not value.strip():
        value = (QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
                 or os.path.join(os.path.expanduser("~"), "Downloads"))
    return os.path.abspath(os.path.expanduser(value))


def bandwidth_bytes(settings):
    """Older settings stored whole multiples of 1,048,576 bytes per second."""
    if "bandwidth_limit_bytes" in settings:
        return settings["bandwidth_limit_bytes"]
    return settings.get("bandwidth_limit", 0) * 1024**2


def load_settings(notify=None):
    default_downloads = download_directory()

    default_settings = {
        "theme": "Dark",
        "default_save_dir": default_downloads,
        "max_workers": 3,
        "max_connections": 4,
        "extract_after_download": False,
        "verify_before_extract": False,
        "auto_retry_errors": False,
        "captcha_timeout": 10,
        "show_solver_browser": False,
        "column_widths": {},
        "skip_delete_confirmation": False,
        "show_warning_dialog": False,
        "last_update_check": 0.0,
        "start_with_windows": False,
        "close_to_tray": False,
        "desktop_notifications": True,
        "arrange_by": "Folder",
        "arrange_reversed": False,
        "window_geometry": "",
        "size_unit": "MB",
    }
    settings_path = get_settings_path()
    if os.path.exists(settings_path):
        for candidate in (settings_path, settings_path + ".recovery"):
            try:
                with open(candidate, encoding="utf-8") as f:
                    loaded = json.load(f)
                if not isinstance(loaded, dict):
                    continue
                if candidate != settings_path:
                    loaded.pop("pending_update", None)
                    if notify:
                        notify("Settings restored from the recovery copy.")
                default_settings.update(loaded)
                break
            except (OSError, ValueError, RecursionError):
                continue
        else:
            if notify:
                notify("Settings could not be read. Using defaults.")
    return default_settings

def save_settings(settings):
    try:
        user_stats.atomic_write_json(get_settings_path(), settings)
        user_stats.save_settings_copy(get_settings_path(), settings)
        return True
    except Exception as e:
        logging.error("Failed to save settings: %s", e)
        return False

AVAILABLE_THEMES = ("Dark", "Light", "Navy", "Coffee", "Plum", "Nord", "Pine", "Linen")

APP_NAME = "PlatinumSpoon"
APP_DISPLAY_NAME = f"{APP_NAME} {APP_VERSION}"

AUTO_SHUTDOWN_WORK_STATUSES = {
    "Pending", "Starting...", "Solving CAPTCHA...",
    "Waiting for you to solve CAPTCHA", "Downloading", "Pausing...",
    "Extracting...",
}


def is_auto_shutdown_terminal(status):
    """Return whether a queue item has no work left to perform."""
    return (
        status in {
            "Completed", "Extracted", "Extract Cancelled", "Cancelled",
            "Error", "CAPTCHA Timeout",
        }
        or status.startswith("Error")
        or status.startswith("Extract Error")
    )


def auto_shutdown_command(platform_name=None):
    """Build the platform command used after the queue finishes."""
    platform_name = platform_name or sys.platform
    if platform_name == "win32":
        return [
            "shutdown.exe", "/s", "/t", "60", "/c",
            f"{APP_DISPLAY_NAME} finished the download queue.",
        ]
    if platform_name == "darwin":
        return [
            "osascript", "-e",
            'tell application "System Events" to shut down',
        ]
    return ["shutdown", "-h", "+1"]


def get_windows_startup_command():
    """Return the per-user Windows startup command for this installation."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    return f'"{sys.executable}" "{os.path.abspath(__file__)}"'


def set_start_with_windows(enabled):
    """Add or remove the app from the current user's Windows Run key."""
    if sys.platform != "win32":
        return (not enabled), "Start with Windows is only available on Windows."
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        )
        try:
            if enabled:
                winreg.SetValueEx(
                    key, APP_NAME, 0, winreg.REG_SZ,
                    get_windows_startup_command(),
                )
            else:
                for value_name in (APP_NAME, "SilverSpoon", "SilverSpoon Enhanced"):
                    try:
                        winreg.DeleteValue(key, value_name)
                    except FileNotFoundError:
                        pass
        finally:
            winreg.CloseKey(key)
        return True, ""
    except Exception as e:
        return False, str(e)


def apply_theme(app, theme_name):
    if theme_name not in AVAILABLE_THEMES:
        theme_name = "Dark"
    if theme_name == "Dark":
        app.setStyle("Fusion")
        dark_palette = QPalette()
        dark_palette.setColor(QPalette.ColorRole.Window, QColor("#0f1115"))
        dark_palette.setColor(QPalette.ColorRole.WindowText, QColor("#e6edf3"))
        dark_palette.setColor(QPalette.ColorRole.Base, QColor("#0d0f14"))
        dark_palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#161922"))
        dark_palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#1c212c"))
        dark_palette.setColor(QPalette.ColorRole.ToolTipText, QColor("#f0f6fc"))
        dark_palette.setColor(QPalette.ColorRole.Text, QColor("#e6edf3"))
        dark_palette.setColor(QPalette.ColorRole.Button, QColor("#21262d"))
        dark_palette.setColor(QPalette.ColorRole.ButtonText, QColor("#c9d1d9"))
        dark_palette.setColor(QPalette.ColorRole.BrightText, QColor("#ff7b72"))
        dark_palette.setColor(QPalette.ColorRole.Link, QColor("#58a6ff"))
        dark_palette.setColor(QPalette.ColorRole.Highlight, QColor("#1f6feb"))
        dark_palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
        app.setPalette(dark_palette)
        app.setStyleSheet(DARK_THEME_QSS)
    elif theme_name == "Light":
        app.setStyle("windowsvista" if sys.platform == "win32" else "Fusion")
        light_palette = QPalette()
        light_palette.setColor(QPalette.ColorRole.Window, QColor("#f6f8fa"))
        light_palette.setColor(QPalette.ColorRole.WindowText, QColor("#1f2328"))
        light_palette.setColor(QPalette.ColorRole.Base, QColor("#ffffff"))
        light_palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#f6f8fa"))
        light_palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#24292f"))
        light_palette.setColor(QPalette.ColorRole.ToolTipText, QColor("#ffffff"))
        light_palette.setColor(QPalette.ColorRole.Text, QColor("#1f2328"))
        light_palette.setColor(QPalette.ColorRole.Button, QColor("#f6f8fa"))
        light_palette.setColor(QPalette.ColorRole.ButtonText, QColor("#24292f"))
        light_palette.setColor(QPalette.ColorRole.BrightText, QColor("#cf222e"))
        light_palette.setColor(QPalette.ColorRole.Link, QColor("#0969da"))
        light_palette.setColor(QPalette.ColorRole.Highlight, QColor("#0969da"))
        light_palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
        app.setPalette(light_palette)
        app.setStyleSheet(LIGHT_THEME_QSS)
    else:
        themed_palettes = {
            "Nord": {
                "window": "#2e3440", "text": "#eceff4", "base": "#272e3b",
                "alternate": "#3b4252", "tooltip": "#434c5e",
                "button": "#434c5e", "button_text": "#eceff4",
                "bright": "#ef98a0", "accent": "#40628a", "link": "#88c0d0",
                "qss": NORD_THEME_QSS,
            },
            "Pine": {
                "window": "#102522", "text": "#e4f4e9", "base": "#0c1b19",
                "alternate": "#18342f", "tooltip": "#25473f",
                "button": "#25473f", "button_text": "#e4f4e9",
                "bright": "#ffa99f", "accent": "#216553", "link": "#83dfbf",
                "qss": PINE_THEME_QSS,
            },
            "Linen": {
                "window": "#f4eddd", "text": "#382b24", "base": "#fffbf1",
                "alternate": "#f4eddd", "tooltip": "#fffbf1",
                "button": "#f4eddd", "button_text": "#463930",
                "bright": "#a32920", "accent": "#a04628",
                "qss": LINEN_THEME_QSS,
            },
            "Navy": {
                "window": "#091525", "text": "#e8f2ff", "base": "#07111f",
                "alternate": "#12243a", "tooltip": "#142a44",
                "button": "#18314d", "button_text": "#c7d7ea",
                "bright": "#fb7185", "accent": "#0369a1", "link": "#0ea5e9",
                "qss": NAVY_THEME_QSS,
            },
            "Coffee": {
                "window": "#21150e", "text": "#f3e6d5", "base": "#1a120d",
                "alternate": "#302016", "tooltip": "#38261b",
                "button": "#422d20", "button_text": "#ddcbb5",
                "bright": "#f08080", "accent": "#9a5b2b", "link": "#cf8245",
                "qss": COFFEE_THEME_QSS,
            },
            "Plum": {
                "window": "#1d1022", "text": "#f4e9fa", "base": "#160d1a",
                "alternate": "#2b1732", "tooltip": "#321b3b",
                "button": "#3b2345", "button_text": "#dfcbea",
                "bright": "#fb7185", "accent": "#8134be", "link": "#a855f7",
                "qss": PLUM_THEME_QSS,
            },
        }
        colors = themed_palettes[theme_name]
        app.setStyle("Fusion")
        palette = QPalette()
        palette.setColor(QPalette.ColorRole.Window, QColor(colors["window"]))
        palette.setColor(QPalette.ColorRole.WindowText, QColor(colors["text"]))
        palette.setColor(QPalette.ColorRole.Base, QColor(colors["base"]))
        palette.setColor(QPalette.ColorRole.AlternateBase, QColor(colors["alternate"]))
        palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(colors["tooltip"]))
        palette.setColor(QPalette.ColorRole.ToolTipText, QColor(colors["text"]))
        palette.setColor(QPalette.ColorRole.Text, QColor(colors["text"]))
        palette.setColor(QPalette.ColorRole.Button, QColor(colors["button"]))
        palette.setColor(QPalette.ColorRole.ButtonText, QColor(colors["button_text"]))
        palette.setColor(QPalette.ColorRole.BrightText, QColor(colors["bright"]))
        palette.setColor(QPalette.ColorRole.Link, QColor(colors.get("link", colors["accent"])))
        palette.setColor(QPalette.ColorRole.Highlight, QColor(colors["accent"]))
        palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
        app.setPalette(palette)
        app.setStyleSheet(colors["qss"])

def format_error_message(error, max_length=160):
    text = str(error).strip()
    lower_text = text.lower()
    error_type = type(error).__name__

    if "connectionabortederror" in lower_text or "10053" in text:
        return "Connection was aborted by your computer or network security software. Try again, or check firewall/antivirus settings."
    if "connection reset" in lower_text or "connectionreseterror" in lower_text:
        return "Connection was reset by the server or your network. Try again later."
    if "timed out" in lower_text or "timeout" in lower_text:
        return "The connection timed out. Check your network and try again."

    if not text:
        return error_type

    text = re.sub(r"\s+", " ", text)
    text = redact_sensitive_text(text)
    if len(text) > max_length:
        text = text[:max_length].rstrip() + "..."
    return f"{error_type}: {text}"


class QueueToolbar(QWidget):
    """Keep the original single row whenever both groups fit."""
    def __init__(self, actions, options):
        super().__init__()
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.addLayout(actions)
        self.row.addLayout(options)
        self.actions, self.options = actions, options
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def minimumSizeHint(self):
        return self.actions.minimumSize().expandedTo(self.options.minimumSize())

    def resizeEvent(self, event):
        width = self.actions.sizeHint().width() + self.options.sizeHint().width() + self.row.spacing()
        direction = QHBoxLayout.Direction
        self.row.setDirection(direction.LeftToRight if event.size().width() >= width
                              else direction.TopToBottom)
        super().resizeEvent(event)


class LinkEditor(QTextEdit):
    links_pasted = pyqtSignal(object)

    def insertFromMimeData(self, source):
        self.links_pasted.emit(source)


class WebpageLinkScraperThread(QThread):
    """Fetch a web page in the background and pull out supported links."""

    links_found = pyqtSignal(list)
    scrape_failed = pyqtSignal(str)
    _DOWNLOAD_EXTENSIONS = (
        ".rar", ".zip", ".7z", ".001", ".iso", ".tar", ".gz", ".xz", ".zst",
        ".bin", ".exe", ".msi", ".dmg", ".apk", ".pdf", ".mkv", ".mp4",
        ".mp3", ".flac", ".torrent",
    )

    def __init__(self, target_url, parent=None, registry=None, browser=None):
        super().__init__(parent)
        self.browser = browser
        self.hosts_only = is_paste_url(target_url)
        self.target_url = target_url
        self.registry = registry

    @classmethod
    def _looks_like_download(cls, link):
        try:
            parsed = urllib.parse.urlparse(link)
        except Exception:
            return False
        candidates = [urllib.parse.unquote(parsed.path).lower()]
        if parsed.fragment:
            candidates.append(urllib.parse.unquote(parsed.fragment).lower())
        return any(c.endswith(cls._DOWNLOAD_EXTENSIONS) for c in candidates)

    def run(self):
        scraper = None
        try:
            page_links = scan_paste(self.target_url, self.browser, self.isInterruptionRequested)
            if page_links is None:
                scraper = curl_requests.Session(
                    impersonate="chrome", discard_cookies=True)
                res = request_with_safe_redirects(
                    scraper, "GET", self.target_url, headers={}, cookies={},
                    timeout=20)
                if res.status_code != 200:
                    self.scrape_failed.emit(f"Server returned HTTP {res.status_code}")
                    return
                page_links = linkfiles.extract_urls(res.text)
            if self.isInterruptionRequested():
                return
            registry = self.registry or default_registry()
            supported = []
            for link in page_links:
                try:
                    provider = registry.lookup(link)
                except UnsupportedLink:
                    continue
                if provider is registry.direct:
                    if self.hosts_only:
                        # A registered share host can also serve direct file paths.
                        origin = urllib.parse.urlsplit(link)._replace(path="/", query="", fragment="")
                        if registry.lookup(origin.geturl()) is registry.direct:
                            continue
                    elif not self._looks_like_download(link):
                        continue
                supported.append(link)
            self.links_found.emit(supported)
        except PasteScanError as exc:
            if not self.isInterruptionRequested():
                self.scrape_failed.emit(str(exc))
        except Exception as e:
            if not self.isInterruptionRequested():
                self.scrape_failed.emit("Could not read the paste." if self.hosts_only
                                        else redact_sensitive_text(str(e)))
        finally:
            self.target_url = None
            if scraper is not None:
                try:
                    scraper.close()
                except Exception:
                    pass


class ButtonlessInfoDialog(QDialog):
    """Simple rich-text dialog with no OK/Cancel buttons (close with the X)."""

    def __init__(self, title, html, parent=None, minimum_width=600):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(minimum_width)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        content = QTextBrowser()
        content.setOpenExternalLinks(True)
        content.setFrameShape(QFrame.Shape.NoFrame)
        content.setHtml(html)
        self.resize(minimum_width, 200)
        layout.addWidget(content)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._fit_height)

    def _fit_height(self):
        """Size the dialog to the rendered text once the viewport width is known."""
        content = self.findChild(QTextBrowser)
        if content is None:
            return
        chrome = self.height() - content.viewport().height()
        document_height = content.document().size().height()
        wanted = int(max(160, min(600, document_height + chrome + 6)))
        if abs(wanted - self.height()) > 2:
            self.resize(self.width(), wanted)


class ChangelogDialog(QDialog):
    """In-app viewer for the bundled CHANGELOG.md."""

    def __init__(self, base_dir, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Release Notes - {APP_NAME}")
        self.resize(720, 560)
        layout = QVBoxLayout(self)
        changelog_path = os.path.join(base_dir, "CHANGELOG.md")
        if os.path.exists(changelog_path):
            try:
                content = Path(changelog_path).read_text(encoding="utf-8")
            except Exception as e:
                content = f"Failed to load CHANGELOG.md:\n{e}"
        else:
            content = "CHANGELOG.md was not included in this build."
        text_edit = QTextEdit()
        text_edit.setReadOnly(True)
        text_edit.setMarkdown(content)
        layout.addWidget(text_edit)
        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)


class StatisticsDialog(QDialog):
    """Lifetime download statistics plus settings/statistics backup tools."""

    def __init__(self, stats, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Download Statistics")
        self.setMinimumWidth(480)
        self.stats = stats

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Lifetime totals for completed downloads. Totals are kept even "
            "after the downloaded files are removed."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.total_label = QLabel()
        self.count_label = QLabel()
        self.first_label = QLabel()
        self.last_label = QLabel()
        form.addRow("Total downloaded:", self.total_label)
        form.addRow("Completed downloads:", self.count_label)
        form.addRow("First download:", self.first_label)
        form.addRow("Most recent:", self.last_label)
        layout.addLayout(form)

        button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        backup_btn = button_box.addButton(
            "Back Up Settings && Stats...",
            QDialogButtonBox.ButtonRole.ActionRole,
        )
        restore_btn = button_box.addButton(
            "Restore Backup...",
            QDialogButtonBox.ButtonRole.ActionRole,
        )
        backup_btn.clicked.connect(self._backup)
        restore_btn.clicked.connect(self._restore)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)
        self.refresh(stats)

    def refresh(self, stats):
        self.stats = user_stats.normalize_stats(stats)
        self.total_label.setText(
            format_byte_total(self.stats["total_downloaded_bytes"]))
        self.count_label.setText(str(self.stats["completed_downloads"]))
        first = self.stats["first_download_at"]
        last = self.stats["last_download_at"]
        self.first_label.setText(
            _dt.datetime.fromtimestamp(first).strftime("%Y-%m-%d %H:%M")
            if first else "-")
        self.last_label.setText(
            _dt.datetime.fromtimestamp(last).strftime("%Y-%m-%d %H:%M")
            if last else "-")

    def _backup(self):
        parent = self.parent()
        if parent is not None and hasattr(parent, "backup_settings_and_stats"):
            parent.backup_settings_and_stats()

    def _restore(self):
        parent = self.parent()
        if parent is not None and hasattr(parent, "restore_settings_and_stats"):
            if parent.restore_settings_and_stats():
                self.refresh(parent.user_stats)


class WarningDialog(QDialog):
    """Quick-start tutorial opened from Help → Tutorial."""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} Tutorial")
        self.setMinimumWidth(560)
        self.resize(640, 620)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)

        content = QTextEdit()
        content.setReadOnly(True)
        content.setHtml(
            f"<h2 align='center'>Welcome to {APP_NAME}!</h2>"
            "<h3>Your first download</h3>"
            "<ol><li>Choose <b>Save To</b> and paste one link per line.</li>"
            "<li>Click <b>Add to Queue</b> and name the batch folder.</li>"
            "<li>Check the files you want and click <b>Start / Resume</b>. "
            "Complete any browser check that appears.</li>"
            "<li>Right-click a completed file and choose <b>Open Folder</b>.</li></ol>"
            "<p><b>Checked files take priority over highlighted rows.</b> "
            "Clear other checkmarks before acting on a single file.</p>"
            "<h3>Keyboard shortcuts in the queue</h3>"
            "<table width='100%' cellspacing='4' cellpadding='3'>"
            "<tr><td width='32%'><b>S</b></td>"
            "<td>Start or resume selected downloads</td></tr>"
            "<tr><td><b>P</b></td><td>Pause selected downloads</td></tr>"
            "<tr><td><b>Space</b></td><td>Pause if the first selected download is starting "
            "or downloading. Otherwise start or resume the selection.</td></tr>"
            "<tr><td><b>C</b></td><td>Cancel selected downloads</td></tr>"
            "<tr><td><b>R</b></td><td>Retry failed downloads</td></tr>"
            "<tr><td><b>F</b></td>"
            "<td>Force Redownload shows which files it will delete or keep before restarting</td></tr>"
            "<tr><td><b>Delete</b></td>"
            "<td>Remove selected tasks from the queue</td></tr>"
            "</table>"
            "<h3>Tips</h3>"
            "<p><b>Multipart archives</b><br>Keep every part in the same batch. "
            "Use <b>Auto-Extract</b> or right-click and choose <b>Extract Now</b> "
            "after all parts finish.</p>"
            "<p><b>Interrupted downloads</b><br>Wait for <b>Paused</b> before "
            "resuming. After an error, try <b>Retry</b> first.</p>"
            "<p><b>Queue and tray</b><br>Click a column heading to sort, click "
            "it again to reverse, or drag rows to reorder them. Enable "
            "&quot;Minimize to system tray when closing&quot; in Settings "
            "&rarr; General to keep downloads running in the background.</p>"
        )
        layout.addWidget(content, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class SettingsDialog(QDialog):
    def __init__(self, current_settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(480)

        self.current_settings = current_settings

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        general_tab = QWidget()
        general_layout = QFormLayout(general_tab)
        self.tabs.addTab(general_tab, "General")

        downloads_tab = QWidget()
        downloads_layout = QFormLayout(downloads_tab)
        self.tabs.addTab(downloads_tab, "Downloads")

        # General: lifecycle, notifications and interface options.
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(list(AVAILABLE_THEMES))
        self.theme_combo.setCurrentText(self.current_settings.get("theme", "Dark"))
        general_layout.addRow("Application Theme:", self.theme_combo)

        self.start_with_windows_checkbox = QCheckBox()
        self.start_with_windows_checkbox.setChecked(
            bool(self.current_settings.get("start_with_windows", False))
            if sys.platform == "win32" else False
        )
        self.start_with_windows_checkbox.setEnabled(sys.platform == "win32")
        if sys.platform != "win32":
            self.start_with_windows_checkbox.setToolTip(
                "Start with Windows is only available on Windows.")
        general_layout.addRow("Start with Windows:", self.start_with_windows_checkbox)

        self.close_to_tray_checkbox = QCheckBox()
        self.close_to_tray_checkbox.setChecked(
            bool(self.current_settings.get("close_to_tray", False)))
        general_layout.addRow(
            "Minimize to system tray when closing:", self.close_to_tray_checkbox)

        self.desktop_notifications_checkbox = QCheckBox()
        self.desktop_notifications_checkbox.setChecked(
            bool(self.current_settings.get("desktop_notifications", True)))
        general_layout.addRow(
            "Enable Desktop Notifications:", self.desktop_notifications_checkbox)

        self.skip_delete_checkbox = QCheckBox()
        self.skip_delete_checkbox.setChecked(
            bool(self.current_settings.get("skip_delete_confirmation", False)))
        general_layout.addRow("Skip queue removal confirmation:", self.skip_delete_checkbox)

        # Downloads: paths, concurrency and host preferences.
        dir_layout = QHBoxLayout()
        default_dir = self.current_settings.get(
            "default_save_dir", download_directory())
        self.dir_input = QLineEdit(default_dir)
        self.dir_input.setToolTip(default_dir)
        self.dir_input.textChanged.connect(self.dir_input.setToolTip)
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self.browse_dir)
        dir_layout.addWidget(self.dir_input)
        dir_layout.addWidget(browse_btn)
        downloads_layout.addRow(QLabel("Default Save Directory:"))
        downloads_layout.addRow(dir_layout)

        self.workers_spinbox = QSpinBox()
        self.workers_spinbox.setRange(1, 10)
        self.workers_spinbox.setValue(self.current_settings.get("max_workers", 3))
        downloads_layout.addRow("Max Concurrent Downloads:", self.workers_spinbox)

        self.connections_spinbox = QSpinBox()
        self.connections_spinbox.setRange(1, 16)
        self.connections_spinbox.setValue(self.current_settings.get("max_connections", 4))
        self.connections_spinbox.setToolTip(
            "Parallel connections per file for direct links (FileKeeper and other "
            "plain download links). 1 turns multi-connection downloads off.")
        downloads_layout.addRow("Connections per Download:", self.connections_spinbox)

        self.bandwidth_spinbox = QSpinBox()
        self.bandwidth_spinbox.setRange(0, 1_048_576)  # 0 means unlimited
        self.bandwidth_spinbox.setSuffix(" KB/s")
        self.bandwidth_spinbox.setSpecialValueText("Unlimited")
        self.initial_rate = bandwidth_bytes(self.current_settings)
        self.bandwidth_spinbox.setValue(round(self.initial_rate / 1000))
        downloads_layout.addRow("Global Bandwidth Limit (KB/s):", self.bandwidth_spinbox)

        self.captcha_spinbox = QSpinBox()
        self.captcha_spinbox.setRange(5, 120)
        self.captcha_spinbox.setSuffix(" seconds")
        self.captcha_spinbox.setValue(self.current_settings.get("captcha_timeout", 10))
        downloads_layout.addRow("CAPTCHA Solve Timeout:", self.captcha_spinbox)

        self.show_solver_checkbox = QCheckBox()
        self.show_solver_checkbox.setChecked(
            self.current_settings.get("show_solver_browser", False))
        self.show_solver_checkbox.setToolTip(
            "Show the browser during resolution. When off, no window opens until you "
            "click Open verification browser. Applies to the next check.")
        downloads_layout.addRow("Show the CAPTCHA browser window:", self.show_solver_checkbox)

        self.extract_checkbox = QCheckBox()
        self.extract_checkbox.setChecked(
            self.current_settings.get("extract_after_download", False))
        downloads_layout.addRow(
            "Extract after download by default:", self.extract_checkbox)

        self.verify_checkbox = QCheckBox()
        self.verify_checkbox.setChecked(self.current_settings.get("verify_before_extract", False))
        self.verify_checkbox.setToolTip(
            "Run a read-only 7-Zip test before Auto-Extract. This reads the archives "
            "twice and stops extraction if a test fails. Extract Now stays manual.")
        downloads_layout.addRow("Verify archives before Auto-Extract:", self.verify_checkbox)

        self.auto_retry_checkbox = QCheckBox()
        self.auto_retry_checkbox.setChecked(
            self.current_settings.get("auto_retry_errors", False))
        downloads_layout.addRow(
            "Automatically retry failed downloads (up to 3 times):",
            self.auto_retry_checkbox)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel)
        self.reset_btn = button_box.addButton(
            "Reset Defaults", QDialogButtonBox.ButtonRole.ResetRole)
        self.reset_btn.clicked.connect(self.reset_to_defaults)
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)
        width = self.dir_input.fontMetrics().horizontalAdvance(default_dir) + 200
        available = self.screen().availableGeometry()
        self.resize(min(max(760, width), available.width() - 32), self.sizeHint().height() + 16)

    def browse_dir(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Select Save Directory", self.dir_input.text())
        if folder:
            self.dir_input.setText(os.path.abspath(folder))

    def reset_to_defaults(self):
        reply = QMessageBox.question(
            self, 'Confirm Reset',
            "Are you sure you want to reset all settings to their default values? "
            "(Includes showing warnings and UI sizes)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            default_dir = download_directory()
            self.theme_combo.setCurrentText("Dark")
            self.dir_input.setText(default_dir)
            self.workers_spinbox.setValue(3)
            self.connections_spinbox.setValue(4)
            self.bandwidth_spinbox.setValue(0)
            self.captcha_spinbox.setValue(10)
            self.show_solver_checkbox.setChecked(False)
            self.extract_checkbox.setChecked(False)
            self.verify_checkbox.setChecked(False)
            self.auto_retry_checkbox.setChecked(False)
            self.skip_delete_checkbox.setChecked(False)
            self.start_with_windows_checkbox.setChecked(False)
            self.close_to_tray_checkbox.setChecked(False)
            self.desktop_notifications_checkbox.setChecked(True)

            # Reset background invisible settings as well
            self.current_settings["column_widths"] = {}
            self.current_settings["show_warning_dialog"] = False

    def get_updated_settings(self):
        return {
            "theme": self.theme_combo.currentText(),
            "default_save_dir": self.dir_input.text(),
            "max_workers": self.workers_spinbox.value(),
            "max_connections": self.connections_spinbox.value(),
            "bandwidth_limit_bytes": (self.initial_rate if self.bandwidth_spinbox.value() ==
                                      round(self.initial_rate / 1000) else self.bandwidth_spinbox.value() * 1000),
            "captcha_timeout": self.captcha_spinbox.value(),
            "show_solver_browser": self.show_solver_checkbox.isChecked(),
            "extract_after_download": self.extract_checkbox.isChecked(),
            "verify_before_extract": self.verify_checkbox.isChecked(),
            "auto_retry_errors": self.auto_retry_checkbox.isChecked(),
            "skip_delete_confirmation": self.skip_delete_checkbox.isChecked(),
            "start_with_windows": (
                self.start_with_windows_checkbox.isChecked()
                if sys.platform == "win32" else False
            ),
            "close_to_tray": self.close_to_tray_checkbox.isChecked(),
            "desktop_notifications": self.desktop_notifications_checkbox.isChecked(),
            "arrange_by": self.current_settings.get("arrange_by", "Folder"),
            "arrange_reversed": self.current_settings.get("arrange_reversed", False),
            "column_widths": self.current_settings.get("column_widths", {}),
            "show_warning_dialog": False,
            "last_update_check": self.current_settings.get("last_update_check", 0.0)
        }


class TimePicker(QWidget):
    """Hour / minute / AM-PM dropdowns. Reads and writes 24-hour 'HH:mm'
    internally so the stored schedule format is unchanged; the user sees a
    clear 12-hour time with an explicit AM/PM instead of a bare spinbox."""

    def __init__(self, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.hour = QComboBox()
        self.hour.addItems([f"{h:02d}" for h in range(1, 13)])
        self.minute = QComboBox()
        self.minute.addItems([f"{m:02d}" for m in range(60)])
        self.ampm = QComboBox()
        self.ampm.addItems(["AM", "PM"])
        row.addWidget(self.hour)
        row.addWidget(QLabel(":"))
        row.addWidget(self.minute)
        row.addWidget(self.ampm)
        row.addStretch()

    def set_hhmm(self, value):
        h12, m, ampm = offpeak.split_12h(value)
        self.hour.setCurrentText(f"{h12:02d}")
        self.minute.setCurrentText(f"{m:02d}")
        self.ampm.setCurrentText(ampm)

    def get_hhmm(self):
        return offpeak.join_24h(int(self.hour.currentText()),
                                int(self.minute.currentText()),
                                self.ampm.currentText())


class DownloadSchedulerDialog(QDialog):
    """Configure a recurring (or one-off) download window, either for the whole
    queue or for a specific set of selected downloads (scope_label)."""

    def __init__(self, schedule, scope_label="entire queue", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Download Scheduler")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)

        scope = QLabel(f"Scheduling: <b>{scope_label}</b>")
        layout.addWidget(scope)

        # --- Window times ---
        times_box = QGroupBox("Window")
        times_form = QFormLayout(times_box)
        self.start_edit = TimePicker()
        self.start_edit.set_hhmm(schedule.get("start", "02:00"))
        self.end_edit = TimePicker()
        self.end_edit.set_hhmm(schedule.get("end", "06:00"))
        times_form.addRow("Start:", self.start_edit)
        times_form.addRow("End:", self.end_edit)
        times_form.addRow(QLabel("<i>End before start = window crosses midnight.</i>"))
        layout.addWidget(times_box)

        # --- Recurrence ---
        rec_box = QGroupBox("Recurrence")
        rec_layout = QVBoxLayout(rec_box)
        self.rec_group = QButtonGroup(self)
        self.weekly_radio = QRadioButton("Repeat weekly on:")
        self.once_radio = QRadioButton("Run once on:")
        self.rec_group.addButton(self.weekly_radio)
        self.rec_group.addButton(self.once_radio)
        rec_layout.addWidget(self.weekly_radio)

        days_row = QHBoxLayout()
        self.day_checks = []
        active_days = set(schedule.get("days", list(range(7))))
        for i, name in enumerate(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]):
            cb = QCheckBox(name)
            cb.setChecked(i in active_days)
            self.day_checks.append(cb)
            days_row.addWidget(cb)
        rec_layout.addLayout(days_row)

        once_row = QHBoxLayout()
        once_row.addWidget(self.once_radio)
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        d = schedule.get("date") or _dt.date.today().isoformat()
        self.date_edit.setDate(QDate.fromString(d, "yyyy-MM-dd"))
        once_row.addWidget(self.date_edit)
        once_row.addStretch()
        rec_layout.addLayout(once_row)
        layout.addWidget(rec_box)

        if schedule.get("recurrence") == "once":
            self.once_radio.setChecked(True)
        else:
            self.weekly_radio.setChecked(True)
        self.rec_group.buttonToggled.connect(self._sync_recurrence_enabled)
        self._sync_recurrence_enabled()

        # --- Power / behaviour ---
        self.wake_cb = QCheckBox("Wake the computer to run downloads (Windows only)")
        self.wake_cb.setChecked(schedule.get("wake_timer", False))
        self.keep_awake_cb = QCheckBox("Keep the computer awake while the window is open")
        self.keep_awake_cb.setChecked(schedule.get("keep_awake", True))
        layout.addWidget(self.wake_cb)
        layout.addWidget(self.keep_awake_cb)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_btn.setText("Add Schedule")
        self.remove_btn = buttons.addButton("Remove Schedule", QDialogButtonBox.ButtonRole.DestructiveRole)
        self.remove_btn.clicked.connect(self._remove_schedule)
        self.remove_btn.setVisible(schedule.get("enabled", False))
        self.is_removed = False
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _remove_schedule(self):
        self.is_removed = True
        self.accept()

    def accept(self):
        if getattr(self, "is_removed", False):
            super().accept()
            return

        # Guard: a weekly schedule with no weekday ticked would never fire.
        if (self.weekly_radio.isChecked()
                and not any(cb.isChecked() for cb in self.day_checks)):
            QMessageBox.warning(self, "No days selected",
                                "Pick at least one day, or choose Run once.")
            return

        # Guard: a one-off schedule with a date that is completely in the past.
        if self.once_radio.isChecked():
            start_date = self.date_edit.date().toPyDate()
            start_t = offpeak.parse_hhmm(self.start_edit.get_hhmm())
            end_t = offpeak.parse_hhmm(self.end_edit.get_hhmm())
            end_date = start_date + _dt.timedelta(days=1) if end_t <= start_t else start_date
            end_dt = _dt.datetime.combine(end_date, end_t)
            if _dt.datetime.now() >= end_dt:
                QMessageBox.warning(self, "Invalid Date",
                                    "The selected one-off schedule window has already passed.\n"
                                    "Please select a current or future date.")
                return
        super().accept()

    def _sync_recurrence_enabled(self, *args):
        weekly = self.weekly_radio.isChecked()
        for cb in self.day_checks:
            cb.setEnabled(weekly)
        self.date_edit.setEnabled(not weekly)

    def get_schedule(self):
        if getattr(self, "is_removed", False):
            return {
                "enabled": False,
                "start": self.start_edit.get_hhmm(),
                "end": self.end_edit.get_hhmm(),
                "recurrence": "once" if self.once_radio.isChecked() else "weekly",
                "days": [i for i, cb in enumerate(self.day_checks) if cb.isChecked()],
                "date": self.date_edit.date().toString("yyyy-MM-dd"),
                "wake_timer": self.wake_cb.isChecked(),
                "keep_awake": self.keep_awake_cb.isChecked(),
            }
        return {
            "enabled": True,
            "start": self.start_edit.get_hhmm(),
            "end": self.end_edit.get_hhmm(),
            "recurrence": "once" if self.once_radio.isChecked() else "weekly",
            "days": [i for i, cb in enumerate(self.day_checks) if cb.isChecked()],
            "date": self.date_edit.date().toString("yyyy-MM-dd"),
            "wake_timer": self.wake_cb.isChecked(),
            "keep_awake": self.keep_awake_cb.isChecked(),
        }

class RemovalDialog(QDialog):
    """Review the exact queue rows affected, grouped by destination."""

    def __init__(self, tasks, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Remove downloads")
        self.reviewed = {task: removal_plan(task) for task in tasks}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        count = len(tasks)
        subject = "1 download" if count == 1 else f"{count} downloads"
        layout.addWidget(QLabel(f"Remove {subject} from the queue?"))

        self.files = tree = QTreeWidget()
        tree.setHeaderLabels(["File name", "Status", "Downloaded", "Disk option"])
        tree.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        tree.setRootIsDecorated(False)
        tree.setItemsExpandable(False)
        tree.setIndentation(12)
        tree.header().setStretchLastSection(False)
        tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3):
            tree.header().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        folders = {}
        for task in tasks:
            directory, name = os.path.split(task.filepath)
            if directory not in folders:
                group = folders[directory] = QTreeWidgetItem(tree, [directory])
                group.setFirstColumnSpanned(True)
                group.setToolTip(0, "<qt>" + html.escape(directory) + "</qt>")
                font = group.font(0)
                font.setBold(True)
                group.setFont(0, font)
            plan = self.reviewed[task]
            if plan.owns_output:
                action = "File + progress" if plan.owns_checkpoint else "File"
            elif plan.owns_checkpoint:
                action = "Progress only"
            else:
                action = "Queue only"
            row = QTreeWidgetItem(folders[directory], [
                name, task.status, format_byte_total(task.downloaded_bytes), action])
            row.setToolTip(0, "<qt>" + html.escape(task.filepath) + "</qt>")
            row.setTextAlignment(2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        tree.expandAll()
        layout.addWidget(tree)

        self.disk = QCheckBox("Also permanently delete the listed download files and progress")
        if not any(plan.targets for plan in self.reviewed.values()):
            self.disk.setChecked(False)
            self.disk.setDisabled(True)
            self.disk.setText("Queue only. No files could be confirmed as belonging to these downloads.")
        self.skip = QCheckBox("Skip this prompt for queue removal only")
        layout.addWidget(self.disk)
        layout.addWidget(self.skip)
        self.warning = QLabel("This bypasses the recycle bin and cannot be undone.")
        self.warning.hide()
        layout.addWidget(self.warning)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.confirm = buttons.addButton("Remove from queue", QDialogButtonBox.ButtonRole.AcceptRole)
        self.confirm.setAutoDefault(False)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.disk.toggled.connect(self._update_action)
        self.resize(840, 210 + min(10, count + len(folders)) * 30)

    def _update_action(self, delete):
        self.skip.setChecked(False)
        self.skip.setVisible(not delete)
        self.warning.setVisible(delete)
        self.confirm.setText("Delete from disk" if delete else "Remove from queue")
        self.confirm.setObjectName("dangerBtn" if delete else "")
        self.confirm.style().unpolish(self.confirm)
        self.confirm.style().polish(self.confirm)


class FolderSelectionDialog(QDialog):
    """Choose files before mutating the download queue."""
    def __init__(self, rows, suggested, skipped, parent):
        super().__init__(parent)
        self.setWindowTitle("Choose files to download")
        self.resize(680, 480)
        self.rows = rows
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.folder = QLineEdit(suggested)
        form.addRow("&Batch folder:", self.folder)
        layout.addLayout(form)
        hint = QLabel("Selected files save together in one folder. Include every part of a split archive.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.part_warning = QLabel()
        self.part_warning.setWordWrap(True)
        self.part_warning.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.part_warning)
        self.part_sets = []
        for group in analyze_filenames(QueuedFile("", name) for _, name, _, _ in rows).sets:
            if group.numbers_present:
                parts = {volume.filename for volume in group.volumes}
                self.part_sets.append((parts, group.missing_filenames))
        if skipped:
            layout.addWidget(QLabel(f"Skipped {skipped} unavailable file(s) or folder(s)."))
        self.files = QTreeWidget()
        self.files.setHeaderLabels(["File", "Size"])
        self.files.setRootIsDecorated(False)
        self.files.setAccessibleName("Files to download")
        self.files.header().setStretchLastSection(False)
        self.files.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.files.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.files)
        for _, name, size, path in rows:
            item = QTreeWidgetItem(self.files, [path + name, self._size(size)])
            item.setToolTip(0, path + name)
            item.setCheckState(0, Qt.CheckState.Checked)
        controls = QHBoxLayout()
        for label, state in (("Select All", Qt.CheckState.Checked),
                             ("Clear All", Qt.CheckState.Unchecked)):
            button = QPushButton(label)
            button.clicked.connect(lambda _, value=state: self.select_all(value))
            controls.addWidget(button)
        self.summary = QLabel()
        controls.addWidget(self.summary)
        controls.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.add = buttons.addButton("Add to Queue", QDialogButtonBox.ButtonRole.AcceptRole)
        self.add.setObjectName("primaryBtn")
        self.add.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        controls.addWidget(buttons)
        layout.addLayout(controls)
        self.files.itemChanged.connect(self.update_summary)
        self.folder.textChanged.connect(self.update_summary)
        self.update_summary()

    @staticmethod
    def _size(size):
        if size is None:
            return "Unknown"
        if size < 1024:
            return f"{size} B"
        return format_size_pair(size, size, "Auto").split(" / ")[1]

    def selected_rows(self):
        return [row for i, row in enumerate(self.rows)
                if self.files.topLevelItem(i).checkState(0) == Qt.CheckState.Checked]

    def select_all(self, state):
        self.files.blockSignals(True)
        try:
            for i in range(len(self.rows)):
                self.files.topLevelItem(i).setCheckState(0, state)
        finally:
            self.files.blockSignals(False)
        self.update_summary()

    def update_summary(self):
        selected = self.selected_rows()
        total = sum(size or 0 for _, _, size, _ in selected)
        amount = self._size(total) if all(r[2] is not None for r in selected) else "Size unknown"
        self.summary.setText(f"{len(selected)} of {len(self.rows)} selected · {amount}")
        self.add.setEnabled(bool(selected and self.folder.text().strip()))
        chosen = {name for _, name, _, _ in selected}
        warning = ""
        for parts, gaps in self.part_sets:
            if parts.isdisjoint(chosen):
                continue
            omitted = parts - chosen
            if omitted or gaps:
                sample = min(omitted) if omitted else gaps[0]
                warning = f"Part missing from this selection ({sample}). Auto-Extract may fail."
                break
        if len({os.path.normcase(name) for name in chosen}) < len(selected):
            warning = (warning + " Duplicate filenames will be numbered in the batch folder.").strip()
        self.part_warning.setText(warning)
        self.part_warning.setVisible(bool(warning))


def refused_form_transfer(task, exc):
    # A new GET with the same rejected storage URL only repeats the failure.
    return (isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 503)
            and needs_form_resolution(task.link))


def needs_server_filename(task):
    """Only adopt a server name before reserving the destination."""
    if (task.output_id or os.path.lexists(task.filepath)
            or os.path.lexists(segment_state_path(task.filepath))
            or os.path.lexists(transfer_meta_path(task.filepath))):
        return False
    return os.path.splitext(task.filename)[1].lower() in (
        "", ".php", ".asp", ".aspx", ".jsp", ".cgi", ".do", ".action")


class DownloadTask:
    def __init__(self, link, base_save_dir, folder_name=None):
        self.link = link.strip()
        self.base_save_dir = base_save_dir

        self.filename = filename_from_link(self.link)
        self.file_id = self.link.rstrip('/').split('/')[-1].split('#')[0]
        
        if folder_name:
            self.folder_name = folder_name
        else:
            # Fallback calculate smart directory grouping based on prefix
            match = re.search(r'(.*?)(\.part\d+\.rar|\.rar)$', self.filename, re.IGNORECASE)
            if match:
                self.folder_name = match.group(1).strip('._-')
            else:
                self.folder_name = self.filename.rsplit('.', 1)[0]
            
        self.save_dir = os.path.normpath(os.path.join(self.base_save_dir, self.folder_name))
        self.filepath = os.path.normpath(os.path.join(self.save_dir, self.filename))
        
        self.output_id = None
        self.segmented = False
        self.resume_requested = False
        self.resume_check_percent = None
        self.stepwise = False

        # Stable per-instance id: survives restart (persisted) and uniquely
        # identifies this task even when two tasks share the same link.
        self.uid = uuid.uuid4().hex
        # Resolved direct URL for this task (session-only; not persisted).
        self._dl_url = None
        self._dl_cookies = None
        self._dl_user_agent = None
        # When the task was queued (epoch seconds); 0 for history saved before
        # this was recorded. Shown on the parent row's "Added" column.
        self.added_at = time.time()
        self.status = "Queued"
        self.progress = 0.0
        self.speed = 0.0
        self.downloaded_bytes = 0
        self.total_bytes = 0
        self.error_message = ""
        self.retry_count = 0
        self.retry_at = 0.0
        
        self.pause_flag = False
        self.cancel_flag = False
        self.tree_item = None
        self.is_selected = False

        # App-update tasks download a plain URL (no CAPTCHA/direct-link step)
        # and, once complete, offer to install instead of being extracted.
        self.is_update = False
        self.update_version = None
        # Set once the install prompt has been answered (incl. "Not yet") so it
        # isn't shown again on every launch; installing later goes through the
        # task's "Install Update" menu item.
        self.install_handled = False

        # Extraction progress (0-100) while status is "Extracting...", or None
        # when the extractor doesn't report one. Not persisted.
        self.extract_progress = None
        self.verifying_archive = False
        self.verified_set = None

    def to_dict(self):
        return {
            "uid": self.uid,
            "output_id": self.output_id,
            "segmented": self.segmented,
            "added_at": self.added_at,
            "link": self.link,
            "base_save_dir": self.base_save_dir,
            "folder_name": self.folder_name,
            "status": self.status,
            "error_message": self.error_message,
            "downloaded_bytes": self.downloaded_bytes,
            "total_bytes": self.total_bytes,
            "progress": self.progress,
            "is_update": self.is_update,
            "update_version": self.update_version,
            "install_handled": self.install_handled,
            "filename": self.filename
        }
        
    @classmethod
    def from_dict(cls, data):
        task = cls(data["link"], data["base_save_dir"], data["folder_name"])
        # Ensure it doesn't auto-start if it was active when closed
        if data["status"] in ("Downloading", "Pending", "Starting...", "Resolving Container...", "Pausing...", "Solving CAPTCHA...", "Waiting for you to solve CAPTCHA"):
            task.status = "Paused"
            task.pause_flag = True
        else:
            task.status = data["status"]
            
        # Keep the persisted uid so scheduled targets survive a restart; older
        # history without one keeps the freshly generated uid.
        if data.get("uid"):
            task.uid = data["uid"]
        task.output_id = data.get("output_id")
        task.segmented = bool(data.get("segmented"))
        task.added_at = data.get("added_at", 0.0)
        task.downloaded_bytes = data.get("downloaded_bytes", 0)
        task.total_bytes = data.get("total_bytes", 0)
        task.progress = data.get("progress", 0.0)
        task.error_message = data.get("error_message", "")
        task.is_update = data.get("is_update", False)
        task.update_version = data.get("update_version")
        task.install_handled = data.get("install_handled", False)
        # A name taken from the server (links without an extension carry none).
        if data.get("filename") and data["filename"] != task.filename:
            task.filename = data["filename"]
            task.filepath = os.path.normpath(os.path.join(task.save_dir, task.filename))
        return task

def get_history_path():
    return os.path.expanduser("~/.platinumspoon_history.json")

def _restore_history_row(row):
    # Validate fields used by the UI, scheduler and destination handling
    # before attaching anything to the live queue.
    if not isinstance(row, dict):
        raise ValueError
    for key in ("link", "base_save_dir", "status"):
        value = row.get(key)
        if not isinstance(value, str) or not value.strip() or "\0" in value:
            raise ValueError
    for key in ("folder_name", "filename"):
        value = row.get(key)
        if value is not None and (not isinstance(value, str) or value in (".", "..")
                                  or any(c in value for c in ("/", "\\", "\0"))
                                  or os.path.splitdrive(value)[0]):
            raise ValueError
    for key in ("total_bytes", "downloaded_bytes", "progress", "added_at"):
        value = row.get(key, 0)
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError
    if row.get("added_at"):
        _dt.datetime.fromtimestamp(row["added_at"])
    if not isinstance(row.get("error_message", ""), str):
        raise ValueError
    if row.get("uid") and not isinstance(row["uid"], str):
        raise ValueError
    task = DownloadTask.from_dict(row)
    if task.filename in (".", "..") or task.folder_name in (".", ".."):
        raise ValueError
    return task


def load_history(notify=None):
    path = get_history_path()
    if not os.path.exists(path):
        return []
    for candidate in (path, path + ".recovery"):
        try:
            with open(candidate, encoding="utf-8") as stream:
                rows = json.load(stream)
            if not isinstance(rows, list):
                continue
        except (OSError, ValueError, RecursionError):
            continue
        tasks, seen = [], set()
        for row in rows:
            try:
                task = _restore_history_row(row)
            except (KeyError, TypeError, ValueError, OSError, OverflowError):
                continue
            if task.uid in seen:
                task.uid = uuid.uuid4().hex
            seen.add(task.uid)
            tasks.append(task)
        if rows and not tasks:
            continue
        if candidate != path or len(tasks) != len(rows):
            message = f"Recovered {len(tasks)} queued downloads"
            if candidate != path:
                message += " from the recovery copy"
            if len(tasks) != len(rows):
                message += f". Skipped {len(rows) - len(tasks)} invalid entries"
            if notify:
                notify(message + ".")
        return tasks
    if notify:
        notify("Queue history could not be read. No downloads were restored.")
    return []


def save_history(tasks):
    path = get_history_path()
    try:
        rows = [t.to_dict() for t in tasks]
        user_stats.atomic_write_json(path, rows)
        # Mirror the current queue, including removals. Transient URLs and
        # cookies are excluded by the same serializer used for history.
        user_stats.atomic_write_json(path + ".recovery", rows)
    except (OSError, TypeError, ValueError):
        logging.error("Could not save queue history or its recovery copy.")


class MainWindow(QMainWindow):
    # Emitted from the file-reading thread: ([(package, [urls])], [error text]).
    _links_loaded = pyqtSignal(object, object)
    _repair_requested = pyqtSignal(object, object, object)
    _folder_loaded = pyqtSignal(object, str, int, str)
    _update_verified = pyqtSignal(str, str, str)
    # Emitted when a download result should raise a desktop notification:
    # (title, message, is_error). Delivered on the GUI thread.
    _desktop_notification_requested = pyqtSignal(str, str, bool)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_DISPLAY_NAME)
        self.resize(1000, 650)
        
        if hasattr(sys, '_MEIPASS'):
            self.base_dir = sys._MEIPASS
        else:
            self.base_dir = os.path.dirname(os.path.abspath(__file__))
            
        icon_path = os.path.join(self.base_dir, 'PlatinumSpoon.ico')
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        
        self.settings = load_settings(lambda message: self.statusBar().showMessage(message, 15000))
        self.limiter = BandwidthLimiter(bandwidth_bytes(self.settings))
        self.workers = {}
        self._step_extracting = None
        self.step_runner = StepRunner(
            tools=lambda: (find_unrar(), self._find_extractor()[2]),
            save=self.trigger_history_save)
        self._history_save_timer = QTimer(self)
        self._history_save_timer.setSingleShot(True)
        self._history_save_timer.timeout.connect(lambda: save_history(self.tasks))
        stats_path = get_stats_path()
        stats_existed = os.path.exists(stats_path)
        self.user_stats = user_stats.load_stats(stats_path)
        
        self.tasks = []
        # Live queue search + status filter. View-only: it changes which rows
        # are visible, never checkmarks, the queue order or background work.
        self.queue_filter = queue_filters.QueueFilterState()
        self._queue_filter_saved_expansions = None
        self._queue_filter_shown_count = 0
        self.max_workers = self.settings.get("max_workers", 3)
        captcha_timeout = self.settings.get("captcha_timeout", 10)
        self.turnstile_solver = TurnstileSolver(
            timeout=captcha_timeout, show_window=self.settings.get("show_solver_browser", False),
            background=True)
        self.dl_session = curl_requests.Session(
            impersonate="chrome", discard_cookies=True)
        self.registry = default_registry()
        self.is_all_selected = False
        self.extracted_folders = set()
        self._manual_checks = set()
        self._badge_refresh_at = 0
        self._repair_requested.connect(self._offer_archive_repair, Qt.ConnectionType.QueuedConnection)
        self._force_exit = False
        self._tray_notice_shown = False
        self._auto_shutdown_armed = False
        self._auto_shutdown_triggered = False
        self._auto_shutdown_pending_uids = set()
        self._notified_task_status = {}
        self._notification_lock = threading.Lock()
        self._desktop_notification_requested.connect(self._show_desktop_notification)
        
        self.setup_ui()
        self.restore_saved_window_geometry()
        self.setup_tray_icon()
        self.load_tasks_from_history()
        self.refresh_browser_health()
        self._notified_task_status = {t.uid: t.status for t in self.tasks}
        if not stats_existed:
            # First statistics run: include completed files already in history
            # so the lifetime total is meaningful straight away.
            downloads = []
            for task in self.tasks:
                status = task.status
                if (
                    status in ("Completed", "Extracted", "Extracting...",
                               "Extract Cancelled")
                    or status.startswith("Extract Error")
                ):
                    downloads.append((
                        task.total_bytes or task.downloaded_bytes,
                        task.added_at or time.time(),
                    ))
            self.user_stats = user_stats.seed_from_completed(
                self.user_stats, downloads)
            user_stats.save_stats(self.user_stats, stats_path)
        self.arrange_queue()
        
        if hasattr(sys, 'frozen'):
            self.update_checker = UpdateCheckerThread(APP_VERSION, GITHUB_REPO, get_settings_path())
            self.update_checker.update_available.connect(self.prompt_update)
            self.update_checker.check_finished.connect(self.update_last_check_time)
            self.update_checker.start()

        self.manager_timer = QTimer(self)
        self.manager_timer.timeout.connect(self.download_manager)
        self.manager_timer.start(500)

        self.timer = QTimer()
        self.timer.timeout.connect(self.update_ui)
        self.timer.start(500)

        # Poll each second so a window ends promptly.
        self.schedule = self.settings.get("schedule") or offpeak.default_schedule()
        self.offpeak_controller = offpeak.OffPeakScheduler(self.schedule)
        self.offpeak_session = None
        self.offpeak_session_uids = None
        self._links_loaded.connect(self._on_links_loaded)
        self._folder_cancel = None
        self._folder_loaded.connect(self._finish_folder_import)
        self._update_verified.connect(self._finish_verified_update)
        self._verifying_update = False
        self.setAcceptDrops(True)
        self.sched_timer = QTimer()
        self.sched_timer.timeout.connect(self.scheduler_tick)
        self.sched_timer.start(1000)
        # Kick a first poll shortly after launch so a wake-launched app (or one
        # opened mid-window) starts downloading without waiting a full interval.
        QTimer.singleShot(0, self.scheduler_tick)

        self._refresh_schedule_indicator()
        self._refresh_wake_task()

        # Offer to finish installing an update that was deferred to "next open".
        QTimer.singleShot(1200, self._check_pending_update)

    def closeEvent(self, event):
        self.remember_window_geometry()
        if (
            not self._force_exit
            and self.settings.get("close_to_tray", False)
            and QSystemTrayIcon.isSystemTrayAvailable()
        ):
            event.ignore()
            self.hide()
            self.tray_icon.show()
            if not self._tray_notice_shown:
                self.tray_icon.showMessage(
                    f"{APP_NAME} is still running",
                    "Downloads will continue in the system tray.",
                    QSystemTrayIcon.MessageIcon.Information,
                    3000,
                )
                self._tray_notice_shown = True
            return

        if self._step_extracting:
            QMessageBox.information(self, "Extraction in Progress",
                                    "Wait for this volume to finish or cancel extraction before closing.")
            event.ignore()
            return
        if self.step_runner.open_sets():
            self.manager_timer.stop()
            reply = QMessageBox.warning(
                self, "Unfinished Split Archive",
                "Closing will stop unrar. Earlier volumes have already been deleted. "
                "You will need to download from part 1 again. Close anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if reply != QMessageBox.StandardButton.Yes:
                self.manager_timer.start()
                event.ignore()
                return
        self.step_runner.close()
        if self._folder_cancel is not None:
            self._folder_cancel.set()
        self.manager_timer.stop()
        self.sched_timer.stop()
        for task in self.tasks:
            if task.uid in self.workers:
                task.pause_flag = True
        save_history(self.tasks)
        col_widths = {}
        for i in range(self.tree.columnCount()):
            col_widths[str(i)] = self.tree.columnWidth(i)
        self.settings["column_widths"] = col_widths
        save_settings(self.settings)
        offpeak.allow_sleep()
        scanner = getattr(self, "scraper_thread", None)
        if scanner is not None and scanner.isRunning():
            scanner.requestInterruption()
        self.turnstile_solver.stop()
        if scanner is not None and scanner.isRunning():
            scanner.wait()
        event.accept()

    def remember_window_geometry(self):
        encoded = bytes(self.saveGeometry().toBase64()).decode("ascii")
        self.settings["window_geometry"] = encoded
        save_settings(self.settings)

    def restore_saved_window_geometry(self):
        encoded = self.settings.get("window_geometry", "")
        if not encoded:
            return
        try:
            self.restoreGeometry(QByteArray.fromBase64(encoded.encode("ascii")))
        except (TypeError, ValueError):
            logging.warning("Ignored invalid saved window geometry.")

    def setup_tray_icon(self):
        self.tray_icon = QSystemTrayIcon(self.windowIcon(), self)
        tray_menu = QMenu(self)
        show_action = tray_menu.addAction(f"Show {APP_NAME}")
        show_action.triggered.connect(self.restore_from_tray)
        tray_menu.addSeparator()
        exit_action = tray_menu.addAction("Exit")
        exit_action.triggered.connect(self.exit_application)
        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.setToolTip(APP_DISPLAY_NAME)
        self.tray_icon.activated.connect(self.handle_tray_activation)
        if (
            self.settings.get("close_to_tray", False)
            and QSystemTrayIcon.isSystemTrayAvailable()
        ):
            self.tray_icon.show()

    def restore_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def handle_tray_activation(self, reason):
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.restore_from_tray()

    def _show_desktop_notification(self, title, message, is_error):
        if not self.settings.get("desktop_notifications", True):
            return
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self._show_linux_notification(title, message, is_error)
            return

        keep_tray_visible = self.settings.get("close_to_tray", False)
        self.tray_icon.show()
        icon = (
            QSystemTrayIcon.MessageIcon.Critical
            if is_error
            else QSystemTrayIcon.MessageIcon.Information
        )
        self.tray_icon.showMessage(title, message, icon, 5000)
        if not keep_tray_visible:
            QTimer.singleShot(6000, self._hide_notification_only_tray_icon)

    def _show_linux_notification(self, title, message, is_error):
        """Fallback for Linux desktops that do not expose a system tray."""
        if not sys.platform.startswith("linux"):
            return
        notify_send = shutil.which("notify-send")
        if not notify_send:
            return
        cmd = [notify_send, "--app-name", APP_NAME]
        if is_error:
            cmd.append("--urgency=critical")
        cmd.extend([title, message])
        try:
            subprocess.Popen(cmd, close_fds=True)
        except Exception:
            logging.debug("Desktop notification fallback failed", exc_info=True)

    def _hide_notification_only_tray_icon(self):
        if not self.settings.get("close_to_tray", False) and self.isVisible():
            self.tray_icon.hide()

    def _notify_download_result(self, task):
        if not self.settings.get("desktop_notifications", True):
            return
        if task.status == "Completed":
            self._desktop_notification_requested.emit(
                "Download Completed",
                f"{task.filename} finished downloading.",
                False,
            )
        elif (
            task.status == "CAPTCHA Timeout"
            or task.status.startswith("Error")
            or task.status.startswith("Extract Error")
        ):
            details = task.error_message or "The download could not be completed."
            self._desktop_notification_requested.emit(
                "Download Failed",
                f"{task.filename}\n{details}",
                True,
            )

    def exit_application(self):
        self._force_exit = True
        if not self.close():
            self._force_exit = False
            return
        self.tray_icon.hide()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def setup_ui(self):
        menu_bar = self.menuBar()

        file_menu = menu_bar.addMenu("&File")

        import_action = QAction("&Import Links from File...", self)
        import_action.triggered.connect(self.import_links_from_file)
        file_menu.addAction(import_action)

        import_dlc_action = QAction("Import &DLC Container...", self)
        import_dlc_action.triggered.connect(self.import_dlc_from_file)
        file_menu.addAction(import_dlc_action)

        scan_page_action = QAction("Import Links from &Web Page...", self)
        scan_page_action.triggered.connect(self.scan_web_page)
        file_menu.addAction(scan_page_action)

        file_menu.addSeparator()

        exit_action = QAction("&Exit", self)
        exit_action.triggered.connect(self.exit_application)
        file_menu.addAction(exit_action)

        view_menu = menu_bar.addMenu("&View")

        self.theme_menu = view_menu.addMenu("&Themes")
        self.theme_action_group = QActionGroup(self)
        self.theme_action_group.setExclusive(True)
        self.theme_actions = {}
        for theme_name in AVAILABLE_THEMES:
            action = QAction(theme_name, self, checkable=True)
            action.triggered.connect(
                lambda checked, name=theme_name: self.switch_theme(name)
            )
            self.theme_action_group.addAction(action)
            self.theme_menu.addAction(action)
            self.theme_actions[theme_name] = action

        current_theme = self.settings.get("theme", "Dark")
        self.theme_actions.get(
            current_theme, self.theme_actions["Dark"]
        ).setChecked(True)

        self.arrange_menu = view_menu.addMenu("&Arrange by")
        self.arrange_action_group = QActionGroup(self)
        self.arrange_action_group.setExclusive(True)
        self.arrange_actions = {}
        for arrange_mode in (
            "File Name", "Folder", "Status", "Progress", "Speed", "ETA",
            "Size", "Added", "Source",
        ):
            action = QAction(arrange_mode, self, checkable=True)
            action.triggered.connect(
                lambda checked, name=arrange_mode: self.set_arrange_mode(name)
            )
            self.arrange_action_group.addAction(action)
            self.arrange_menu.addAction(action)
            self.arrange_actions[arrange_mode] = action

        current_arrange = self.settings.get("arrange_by", "Folder")
        if current_arrange in self.arrange_actions:
            self.arrange_actions[current_arrange].setChecked(True)

        tools_menu = menu_bar.addMenu("&Tools")

        settings_action = QAction("&Settings", self)
        settings_action.triggered.connect(self.open_settings_dialog)
        tools_menu.addAction(settings_action)

        schedule_action = QAction("&Download Scheduler...", self)
        schedule_action.triggered.connect(self.open_queue_scheduler)
        tools_menu.addAction(schedule_action)
        tools_menu.addAction("Manage &Queue…", self.manage_queue)

        tools_menu.addSeparator()

        statistics_action = QAction("&Statistics...", self)
        statistics_action.triggered.connect(self.open_statistics_dialog)
        tools_menu.addAction(statistics_action)

        help_menu = menu_bar.addMenu("&Help")
        help_menu.addAction("Browser Health…", lambda: self.refresh_browser_health(True))

        tutorial_action = QAction("&Tutorial", self)
        tutorial_action.triggered.connect(self.show_warning_dialog)
        help_menu.addAction(tutorial_action)

        contributing_action = QAction("C&ontributing Guide", self)
        contributing_action.triggered.connect(self.show_contributing_dialog)
        help_menu.addAction(contributing_action)

        help_menu.addSeparator()

        github_action = QAction("&GitHub Repository", self)
        github_action.triggered.connect(self.open_github_link)
        help_menu.addAction(github_action)

        contact_action = QAction("&Contact Us", self)
        contact_action.triggered.connect(self.open_contact_link)
        help_menu.addAction(contact_action)

        help_menu.addSeparator()

        check_update_action = QAction("Check for &Updates...", self)
        check_update_action.triggered.connect(self.manual_update_check)
        help_menu.addAction(check_update_action)

        changelog_action = QAction("Release &Notes / Changelog", self)
        changelog_action.triggered.connect(self.show_changelog_dialog)
        help_menu.addAction(changelog_action)

        about_menu = menu_bar.addMenu("&About")

        about_action = QAction("&About PlatinumSpoon", self)
        about_action.triggered.connect(self.show_about_dialog)
        about_menu.addAction(about_action)

        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(10, 2, 10, 8)
        main_layout.setSpacing(6)

        # 1. TOP BENTO GRID: INGESTION HERO & STATUS
        # Left Bento Card: Target Directory & Quick Ingest
        left_card = QFrame()
        left_card.setObjectName("bentoCard")
        left_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        left_layout = QVBoxLayout(left_card)
        left_layout.setContentsMargins(10, 6, 10, 6)
        left_layout.setSpacing(6)

        left_header = QHBoxLayout()
        left_header.setSpacing(6)
        left_title = QLabel("ADD LINKS")
        left_title.setObjectName("sectionTitle")
        left_header.addWidget(left_title)
        left_header.addStretch()

        self.scan_webpage_btn = QPushButton("Scan Web Page")
        self.scan_webpage_btn.setToolTip(
            "Fetch a web page and extract supported download links from it.")
        self.scan_webpage_btn.clicked.connect(self.scan_web_page)
        left_header.addWidget(self.scan_webpage_btn)

        paste_btn = QPushButton("Paste Clipboard")
        paste_btn.clicked.connect(self.paste_from_clipboard)
        left_header.addWidget(paste_btn)
        left_layout.addLayout(left_header)

        self.text_links = LinkEditor()
        self.text_links.links_pasted.connect(self._paste_links)
        self.text_links.setAcceptDrops(False)  # let file drops reach the window
        self.text_links.setPlaceholderText("Paste download links here, one per line.")
        self.text_links.setToolTip(
            "Paste file links, public Gofile folder links or direct download URLs.\n"
            "Use Scan Web Page to find links on a page.")
        self.text_links.setAcceptRichText(False)
        self.text_links.setMinimumHeight(77)
        self.text_links.installEventFilter(self)
        left_layout.addWidget(self.text_links, 1)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(6)
        dir_label = QLabel("Save To:")
        dir_label.setObjectName("statLabel")
        dir_row.addWidget(dir_label)

        default_dir = self.settings.get("default_save_dir", download_directory())
        self.dir_input = QLineEdit(default_dir)
        self.dir_input.setAcceptDrops(False)
        dir_row.addWidget(self.dir_input)

        browse_btn = QPushButton("Browse")
        browse_btn.clicked.connect(self.browse_dir)
        dir_row.addWidget(browse_btn)

        self.add_btn = QPushButton("Add to Queue")
        self.add_btn.setObjectName("primaryBtn")
        self.add_btn.clicked.connect(self.add_links)
        dir_row.addWidget(self.add_btn)

        left_layout.addLayout(dir_row)
        # A splitter (not fixed stretches) so the Live Status card can be
        # dragged wider to show more of the speed graph.
        top_grid = QSplitter(Qt.Orientation.Horizontal)
        top_grid.setChildrenCollapsible(False)
        top_grid.setHandleWidth(8)
        top_grid.addWidget(left_card)

        # Right Bento Card: Global Status & Stats
        right_card = QFrame()
        right_card.setObjectName("statusCard")
        right_layout = QVBoxLayout(right_card)
        right_layout.setContentsMargins(10, 6, 10, 6)
        right_layout.setSpacing(4)

        status_header = QHBoxLayout()
        status_header.setSpacing(6)
        right_title = QLabel("LIVE STATUS")
        right_title.setObjectName("sectionTitle")
        status_header.addWidget(right_title)

        self.schedule_dot = ScheduleDot()
        self.schedule_dot.clicked.connect(self.open_queue_scheduler)
        self.schedule_dot.setVisible(False)
        status_header.addWidget(self.schedule_dot)

        status_header.addStretch()

        self.global_speed_label = QLabel("0.00 MB/s")
        self.global_speed_label.setObjectName("speedDisplay")
        status_header.addWidget(self.global_speed_label)
        right_layout.addLayout(status_header)

        # Samples arrive every 500 ms, so 120 points is about the last minute.
        self.speed_graph = LiveSpeedGraph(max_points=120, speed_label=self.global_speed_label)
        self.speed_graph.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        right_layout.addWidget(self.speed_graph, stretch=1)

        stats_grid = QGridLayout()
        stats_grid.setContentsMargins(0, 2, 0, 0)
        stats_grid.setHorizontalSpacing(10)
        stats_grid.setVerticalSpacing(1)

        self.stat_active_val = QLabel("0")
        self.stat_active_val.setObjectName("statValue")
        stat_active_lbl = QLabel("Active")
        stat_active_lbl.setObjectName("statLabel")
        stats_grid.addWidget(self.stat_active_val, 0, 0)
        stats_grid.addWidget(stat_active_lbl, 1, 0)

        self.stat_queued_val = QLabel("0")
        self.stat_queued_val.setObjectName("statValue")
        stat_queued_lbl = QLabel("Queued")
        stat_queued_lbl.setObjectName("statLabel")
        stats_grid.addWidget(self.stat_queued_val, 0, 1)
        stats_grid.addWidget(stat_queued_lbl, 1, 1)

        self.stat_done_val = QLabel("0")
        self.stat_done_val.setObjectName("statValue")
        stat_done_lbl = QLabel("Done")
        stat_done_lbl.setObjectName("statLabel")
        stats_grid.addWidget(self.stat_done_val, 0, 2)
        stats_grid.addWidget(stat_done_lbl, 1, 2)

        right_layout.addLayout(stats_grid)
        top_grid.addWidget(right_card)
        top_grid.setStretchFactor(0, 65)
        top_grid.setStretchFactor(1, 35)
        top_grid.setSizes([650, 350])

        self.queue_splitter = QSplitter(Qt.Orientation.Vertical)
        self.queue_splitter.setChildrenCollapsible(False)
        self.queue_splitter.setHandleWidth(8)
        self.queue_splitter.addWidget(top_grid)
        queue_panel = QWidget()
        queue_layout = QVBoxLayout(queue_panel)
        queue_layout.setContentsMargins(0, 0, 0, 0)
        self.queue_splitter.addWidget(queue_panel)
        self.queue_splitter.handle(1).setToolTip("Drag to resize the link box and queue")
        self.queue_splitter.setStretchFactor(0, 0)
        self.queue_splitter.setStretchFactor(1, 1)
        main_layout.addWidget(self.queue_splitter, 1)

        # Queue search & status filter row. Compact and keyboard friendly:
        # Ctrl+F focuses the search, Esc clears it, Reset restores every
        # row. Filtering changes visibility only - never the queue itself.
        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)

        self.queue_search_input = QLineEdit()
        self.queue_search_input.setPlaceholderText("Search queue (Ctrl+F)")
        self.queue_search_input.setClearButtonEnabled(True)
        self.queue_search_input.setAcceptDrops(False)
        self.queue_search_input.setToolTip(
            "Search the live queue as you type. Matches file names, batch\n"
            "folder names and host names. Links are never shown.\n"
            "Ctrl+F focuses this box; Esc clears the search.")
        self.queue_search_input.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.queue_search_input.installEventFilter(self)
        filter_row.addWidget(self.queue_search_input)

        self.queue_status_filter = QComboBox()
        self.queue_status_filter.setToolTip(
            "Show only tasks with these statuses. The counts update as the\n"
            "queue changes. All always shows every task.")
        for bucket in queue_filters.STATUS_FILTERS:
            self.queue_status_filter.addItem(bucket, bucket)
        self.queue_status_filter.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToContents)
        filter_row.addWidget(self.queue_status_filter)

        self.queue_filter_reset_btn = QPushButton("Reset")
        self.queue_filter_reset_btn.setToolTip(
            "Clear the search text and the status filter. Every hidden row,\n"
            "the saved expansion state and the queue order are restored.")
        self.queue_filter_reset_btn.clicked.connect(self.reset_queue_filters)
        filter_row.addWidget(self.queue_filter_reset_btn)

        self.queue_filter_count_label = QLabel("")
        self.queue_filter_count_label.setObjectName("statLabel")
        self.queue_filter_count_label.setVisible(False)
        filter_row.addWidget(self.queue_filter_count_label)

        self.queue_search_input.textChanged.connect(
            self._on_queue_search_text_changed)
        self.queue_status_filter.currentIndexChanged.connect(
            self._on_queue_status_filter_changed)

        self.find_queue_shortcut = QShortcut(
            QKeySequence(QKeySequence.StandardKey.Find), self)
        self.find_queue_shortcut.activated.connect(self.focus_queue_search)

        self._verification_request = None
        self.verification_btn = QPushButton("Open verification browser")
        self.verification_btn.setObjectName("primaryBtn")
        self.verification_btn.hide()
        self.verification_btn.clicked.connect(self._open_verification_browser)
        filter_row.addWidget(self.verification_btn)
        self.step_checkbox = QCheckBox("Extract && Delete One by One")
        self.step_checkbox.setToolTip(
            "Download, extract and remove each archive in turn. Split RARs require unrar.")
        self.step_checkbox.clicked.connect(self._toggle_step_mode)
        self._step_enabled = False
        filter_row.addWidget(self.step_checkbox)
        manage = QPushButton("Manage Queue")
        manage.clicked.connect(self.manage_queue)
        filter_row.addWidget(manage)
        queue_layout.addLayout(filter_row)

        # 2. MAIN QUEUE TREE
        self.tree = ReorderableTreeWidget()
        self.tree.setColumnCount(9)
        self.tree.setSortingEnabled(False)
        self.tree.setHeaderLabels([
            "Filename / Folder", "", "Status", "Progress", "Speed",
            "ETA", "Size", "Added", "Source",
        ])
        self.size_unit = self.settings.get("size_unit", "MB")
        if self.size_unit not in SIZE_UNIT_CHOICES:
            self.size_unit = "MB"
        self.tree.header().setSectionsClickable(True)
        self.tree.header().sectionClicked.connect(self.handle_header_arrange)
        self.tree.header().setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.header().customContextMenuRequested.connect(self.show_header_menu)
        self.tree.header().setToolTip(
            "Click a heading to sort; click it again to reverse. Click the "
            "selection-column heading to restore the original queue order. "
            "Right-click for Size units.")

        self.tree.setItemDelegate(ProgressBarDelegate(self.tree))

        # Let the filename column absorb spare window width. Keeping the last
        # section unstretched stops Size from ballooning when the window grows.
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 9):
            self.tree.header().setSectionResizeMode(
                col, QHeaderView.ResizeMode.Interactive)
        self.tree.setColumnWidth(1, 38)
        self.tree.setColumnWidth(7, 130)
        self.tree.setColumnWidth(SOURCE_COL, 95)

        saved_widths = self.settings.get("column_widths", {})
        if saved_widths:
            for i in range(self.tree.columnCount()):
                width = saved_widths.get(str(i))
                if width:
                    # Older defaults persisted an oversized Size column.
                    self.tree.setColumnWidth(i, min(width, 160) if i == 6 else width)
        else:
            self.tree.setColumnWidth(2, 110)
            self.tree.setColumnWidth(3, 110)
            self.tree.setColumnWidth(4, 90)
            self.tree.setColumnWidth(5, 80)
            self.tree.setColumnWidth(6, 140)
            self.tree.setColumnWidth(7, 130)

        self.tree.header().moveSection(1, 0)
        self.tree.header().moveSection(SOURCE_COL, 2)
        self.update_arrange_indicator()

        self.tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.show_tree_context_menu)

        self.tree.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.tree.installEventFilter(self)
        self.tree.viewport().installEventFilter(self)

        self.tree.itemClicked.connect(self.handle_item_clicked)
        self.tree.itemSelectionChanged.connect(self.handle_item_selection_changed)
        self.tree.order_changed.connect(self._on_tree_order_changed)
        queue_layout.addWidget(self.tree, stretch=1)
        self.queue_splitter.setSizes([top_grid.minimumSizeHint().height(), 400])

        # 3. ACTION CONTROLS BAR
        action_layout = QHBoxLayout()
        action_layout.setSpacing(5)
        
        self.select_all_btn = QPushButton("Select All")
        self.select_all_btn.clicked.connect(self.toggle_select_all)
        action_layout.addWidget(self.select_all_btn)
        
        self.start_btn = QPushButton("Start / Resume")
        self.start_btn.setObjectName("successBtn")
        self.start_btn.clicked.connect(self.start_downloads)
        action_layout.addWidget(self.start_btn)
        
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.setObjectName("warningBtn")
        self.pause_btn.clicked.connect(self.pause_selected)
        action_layout.addWidget(self.pause_btn)
        
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("dangerBtn")
        self.cancel_btn.clicked.connect(self.cancel_selected)
        action_layout.addWidget(self.cancel_btn)
        
        self.retry_btn = QPushButton("Retry")
        self.retry_btn.setObjectName("purpleBtn")
        self.retry_btn.clicked.connect(self.retry_selected)
        action_layout.addWidget(self.retry_btn)

        self.force_redownload_btn = QPushButton("Force Redownload")
        self.force_redownload_btn.setObjectName("darkRedBtn")
        self.force_redownload_btn.clicked.connect(self.force_redownload_selected)
        action_layout.addWidget(self.force_redownload_btn)

        self.copy_log_btn = QPushButton("Copy Error Details")
        self.copy_log_btn.clicked.connect(self.copy_selected_error_log)
        action_layout.addWidget(self.copy_log_btn)

        self.copy_links_btn = QPushButton("Copy Links")
        self.copy_links_btn.clicked.connect(self.copy_all_direct_links)
        action_layout.addWidget(self.copy_links_btn)
        
        self.delete_btn = QPushButton("Delete")
        self.delete_btn.clicked.connect(self.delete_selected)
        action_layout.addWidget(self.delete_btn)
        
        for index in range(action_layout.count()):
            action_layout.itemAt(index).widget().setStyleSheet("padding-left: 6px; padding-right: 6px;")
        actions = action_layout
        action_layout = QHBoxLayout()
        action_layout.addStretch()

        self.extract_checkbox = QCheckBox("Auto-Extract")
        self.extract_checkbox.setChecked(self.settings.get("extract_after_download", False))
        action_layout.addWidget(self.extract_checkbox)

        self.auto_shutdown_checkbox = QCheckBox("Auto Shutdown")
        self.auto_shutdown_checkbox.setToolTip(
            "Shut down the computer once every download in the queue finishes.")
        self.auto_shutdown_checkbox.toggled.connect(
            self.handle_auto_shutdown_toggle)
        action_layout.addWidget(self.auto_shutdown_checkbox)
        
        self.clear_btn = QPushButton("Clear Done")
        self.clear_btn.setToolTip("Remove finished queue entries. Both options keep files on disk.")
        clear_menu = QMenu(self.clear_btn)
        clear_menu.addAction("Clear Completed", self.clear_completed)
        clear_menu.addAction("Clear Completed and Cancelled (Entire Queue)", self.clear_finished)
        self.clear_btn.setMenu(clear_menu)
        action_layout.addWidget(self.clear_btn)
        main_layout.addWidget(QueueToolbar(actions, action_layout))

    def keyPressEvent(self, event):
        if self.queue_search_input.hasFocus() or event.modifiers() != Qt.KeyboardModifier.NoModifier:
            return super().keyPressEvent(event)
        if event.key() == Qt.Key.Key_Delete:
            self.delete_selected()
        elif event.key() == Qt.Key.Key_F and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self.force_redownload_selected()
        else:
            super().keyPressEvent(event)

    def eventFilter(self, source, event):
        if (
            hasattr(self, "tree")
            and source is self.tree.viewport()
            and event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and self.tree.itemAt(event.position().toPoint()) is None
        ):
            # Empty-space clicks clear row highlights but never checkboxes or
            # the downloads they represent.
            self.tree.clearSelection()
            self.tree.setCurrentItem(None)
            return True
        if source == self.text_links and event.type() == QEvent.Type.KeyPress:
            if event.matches(QKeySequence.StandardKey.Paste):
                self.paste_from_clipboard()
                return True
        if hasattr(self, "queue_search_input") and source == self.queue_search_input \
                and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                # Esc always clears the search; with nothing to clear it
                # hands focus back to the queue.
                if self.queue_search_input.text():
                    self.queue_search_input.clear()
                else:
                    self.tree.setFocus()
                return True
        if hasattr(self, 'tree') and source == self.tree and event.type() == QEvent.Type.KeyPress:
            # Plain keys only: modified keys (Ctrl+F focuses the search box)
            # must not trigger queue actions.
            if event.modifiers() != Qt.KeyboardModifier.NoModifier:
                return super().eventFilter(source, event)
            if event.key() == Qt.Key.Key_Delete:
                self.delete_selected()
                return True
            if event.key() == Qt.Key.Key_F:
                self.force_redownload_selected()
                return True
            if event.key() == Qt.Key.Key_S:
                self.start_downloads()
                return True
            if event.key() == Qt.Key.Key_P:
                self.pause_selected()
                return True
            if event.key() == Qt.Key.Key_Space:
                selected = self.get_selected_tasks()
                if selected:
                    if selected[0].status in ("Downloading", "Starting..."):
                        self.pause_selected()
                    else:
                        self.start_downloads()
                return True
            if event.key() == Qt.Key.Key_C:
                self.cancel_selected()
                return True
            if event.key() == Qt.Key.Key_R:
                self.retry_selected()
                return True
        return super().eventFilter(source, event)

    def switch_theme(self, theme_name):
        self.settings["theme"] = theme_name
        save_settings(self.settings)
        apply_theme(QApplication.instance(), theme_name)
        if hasattr(self, "theme_actions"):
            self.theme_actions.get(
                theme_name, self.theme_actions["Dark"]
            ).setChecked(True)

    def show_tree_context_menu(self, position):
        item = self.tree.itemAt(position)
        # Only checkmarks on visible rows suppress the click-to-select step:
        # a checked row hidden by a filter does not act on the queue.
        if item and not any(t.tree_item and t.tree_item.checkState(1) == Qt.CheckState.Checked
                            and self._queue_row_visible(t) for t in self.tasks):
            if not item.isSelected():
                self.tree.clearSelection()
            self.tree.setCurrentItem(item)
            item.setSelected(True)

        menu = QMenu(self)
        menu.addAction("[S] Start / Resume", self.start_downloads)
        menu.addAction("[P] Pause", self.pause_selected)
        menu.addAction("[C] Cancel", self.cancel_selected)
        menu.addSeparator()
        menu.addAction("Check Archive Parts", lambda: check_selection(self, verify=False))
        menu.addAction("Verify Integrity", lambda: check_selection(self, verify=True))
        menu.addAction("Extract Now", self.manual_extract_selected)
        # Opening a folder is specific to the clicked row, even if another
        # batch has checked files for a bulk operation.
        batch = (item.parent() or item) if item else None
        directory = batch.data(0, BATCH_PATH_ROLE) if batch else None
        menu.addAction("Open Folder", lambda: self.open_selected_folder(directory))
        if any(t.is_update and t.status == "Completed" for t in self.get_selected_tasks()):
            menu.addAction("Install Update", self.install_selected_update)
        menu.addSeparator()
        menu.addAction("[R] Retry", self.retry_selected)
        if any(self._can_restart_partial(t) for t in self.get_selected_tasks()):
            menu.addAction("Restart and Keep Partial", self.restart_keep_partial)
        menu.addAction("[F] Force Redownload", self.force_redownload_selected)
        menu.addAction("Copy Direct Link", self.copy_selected_direct_link)
        menu.addAction("Copy All Direct Links", self.copy_all_direct_links)
        menu.addAction("Copy Error Details", self.copy_selected_error_log)
        menu.addSeparator()
        menu.addAction("Schedule download at specific interval", self.schedule_selected_downloads)
        menu.addSeparator()
        menu.addAction("Delete", self.delete_selected)
        menu.exec(self.tree.viewport().mapToGlobal(position))

    def _clear_arrange_actions(self):
        if hasattr(self, "arrange_action_group"):
            self.arrange_action_group.setExclusive(False)
            for action in self.arrange_actions.values():
                action.setChecked(False)
            self.arrange_action_group.setExclusive(True)

    def set_arrange_mode(self, mode, reversed_order=False):
        self.settings["arrange_by"] = mode
        self.settings["arrange_reversed"] = bool(reversed_order)
        save_settings(self.settings)
        if mode in getattr(self, "arrange_actions", {}):
            self.arrange_actions[mode].setChecked(True)
        else:
            self._clear_arrange_actions()
        self.update_arrange_indicator()
        self.arrange_queue()

    def handle_header_arrange(self, logical_index):
        if logical_index == 1:
            # The blank selection-column heading restores the original
            # insertion order instead of sorting on the checkbox column.
            self.disable_arrangement()
            return

        current_mode = self.settings.get("arrange_by", "Folder")
        mode = {
            0: current_mode if current_mode in ("File Name", "Folder") else "File Name",
            2: "Status",
            3: "Progress",
            4: "Speed",
            5: "ETA",
            6: "Size",
            7: "Added",
            8: "Source",
        }.get(logical_index)
        if mode:
            reversed_order = (
                not self.settings.get("arrange_reversed", False)
                if current_mode == mode
                else False
            )
            self.set_arrange_mode(mode, reversed_order)

    def disable_arrangement(self):
        self.settings["arrange_by"] = "None"
        self.settings["arrange_reversed"] = False
        save_settings(self.settings)
        self._clear_arrange_actions()
        self.update_arrange_indicator()
        self.arrange_queue()

    def update_arrange_indicator(self):
        if not hasattr(self, "tree"):
            return
        mode = self.settings.get("arrange_by", "Folder")
        if mode == "None":
            self.tree.header().setSortIndicatorShown(False)
            return
        self.tree.header().setSortIndicatorShown(True)
        logical_index = {
            "File Name": 0,
            "Folder": 0,
            "Status": 2,
            "Progress": 3,
            "Speed": 4,
            "ETA": 5,
            "Size": 6,
            "Added": 7,
            "Source": 8,
        }.get(mode, 0)
        descending_modes = {"Progress", "Speed", "Size", "Added"}
        is_descending = mode in descending_modes
        if self.settings.get("arrange_reversed", False):
            is_descending = not is_descending
        order = (
            Qt.SortOrder.DescendingOrder
            if is_descending
            else Qt.SortOrder.AscendingOrder
        )
        self.tree.header().setSortIndicator(logical_index, order)

    @staticmethod
    def _status_sort_key(status):
        status_order = {
            "Downloading": 0,
            "Active": 0,
            "Extracting...": 0,
            "Starting...": 1,
            "Solving CAPTCHA...": 2,
            "Waiting for you to solve CAPTCHA": 2,
            "Pending": 3,
            "Queued": 4,
            "Pausing...": 5,
            "Paused": 6,
            "Contains Errors": 7,
            "Error": 7,
            "CAPTCHA Timeout": 8,
            "Completed": 9,
            "Extracted": 10,
            "Cancelled": 11,
            "Extract Cancelled": 11,
        }
        if status.startswith("Extract Error") or status.startswith("Error"):
            return (7, status.casefold())
        return (status_order.get(status, 12), status.casefold())

    def _task_arrange_key(self, task, mode):
        name_key = (task.filename or "").casefold()
        if mode == "File Name":
            return (name_key,)
        if mode == "Folder":
            return ((task.folder_name or "").casefold(), name_key)
        if mode == "Status":
            return (*self._status_sort_key(task.status), name_key)
        if mode == "Progress":
            return (-float(task.progress), name_key)
        if mode == "Speed":
            return (-float(task.speed), name_key)
        if mode == "ETA":
            if task.speed > 0 and task.total_bytes > task.downloaded_bytes:
                eta = (task.total_bytes - task.downloaded_bytes) / (
                    task.speed * 1024 * 1024
                )
            else:
                eta = float("inf")
            return (eta, name_key)
        if mode == "Size":
            return (-int(task.total_bytes), name_key)
        if mode == "Added":
            return (-float(getattr(task, "added_at", 0) or 0), name_key)
        if mode == "Source":
            return (source_label(task.link).casefold(), name_key)
        return (name_key,)

    def _folder_arrange_key(self, folder_item, mode, item_to_task):
        folder_tasks = [
            item_to_task[id(folder_item.child(i))]
            for i in range(folder_item.childCount())
            if id(folder_item.child(i)) in item_to_task
        ]
        folder_name = folder_item.text(0).casefold()
        if mode == "Folder" or not folder_tasks:
            return (folder_name,)
        if mode == "File Name":
            return (min(task.filename.casefold() for task in folder_tasks), folder_name)
        if mode == "Status":
            return (*self._status_sort_key(folder_item.text(2).removesuffix(" ✓")), folder_name)
        if mode == "Progress":
            known_size = sum(task.total_bytes for task in folder_tasks)
            if known_size:
                progress = sum(task.downloaded_bytes for task in folder_tasks) / known_size
            else:
                progress = sum(task.progress for task in folder_tasks) / len(folder_tasks) / 100
            return (-progress, folder_name)
        if mode == "Speed":
            return (-sum(task.speed for task in folder_tasks), folder_name)
        if mode == "ETA":
            speed = sum(task.speed for task in folder_tasks)
            remaining = sum(
                max(0, task.total_bytes - task.downloaded_bytes)
                for task in folder_tasks if task.total_bytes > 0
            )
            eta = remaining / (speed * 1024 * 1024) if speed > 0 and remaining else float("inf")
            return (eta, folder_name)
        if mode == "Size":
            return (-sum(task.total_bytes for task in folder_tasks), folder_name)
        if mode == "Added":
            return (
                -max(float(getattr(task, "added_at", 0) or 0) for task in folder_tasks),
                folder_name,
            )
        if mode == "Source":
            return (
                min(source_label(task.link).casefold() for task in folder_tasks),
                folder_name,
            )
        return (folder_name,)

    def arrange_queue(self):
        """Reorder folders and their children while preserving queue grouping."""
        if not hasattr(self, "tree"):
            return
        if self.tree.state() == QAbstractItemView.State.DraggingState:
            # A timer tick must not reshape the tree mid-drag.
            return
        mode = self.settings.get("arrange_by", "Folder")
        reversed_order = self.settings.get("arrange_reversed", False)
        item_to_task = {
            id(task.tree_item): task for task in self.tasks if task.tree_item
        }
        insertion_order = {
            id(task.tree_item): index
            for index, task in enumerate(self.tasks) if task.tree_item
        }
        selected_ids = {id(item) for item in self.tree.selectedItems()}
        current_item = self.tree.currentItem()
        current_id = id(current_item) if current_item is not None else None
        self.tree.blockSignals(True)
        self.tree.setUpdatesEnabled(False)
        try:
            folders = [
                self.tree.topLevelItem(i)
                for i in range(self.tree.topLevelItemCount())
            ]
            for folder in folders:
                children = [folder.child(i) for i in range(folder.childCount())]
                if mode == "None":
                    ordered_children = sorted(
                        children, key=lambda item: insertion_order.get(id(item), len(self.tasks))
                    )
                elif all(id(child) in item_to_task for child in children):
                    ordered_children = sorted(
                        children,
                        key=lambda item: self._task_arrange_key(
                            item_to_task[id(item)], mode
                        ),
                        reverse=reversed_order,
                    )
                else:
                    ordered_children = children
                if children != ordered_children:
                    detached = [folder.takeChild(0) for _ in range(folder.childCount())]
                    del detached
                    folder.addChildren(ordered_children)

            if mode == "None":
                ordered_folders = sorted(
                    folders,
                    key=lambda folder: min(
                        (
                            insertion_order.get(id(folder.child(i)), len(self.tasks))
                            for i in range(folder.childCount())
                        ),
                        default=len(self.tasks),
                    ),
                )
            else:
                ordered_folders = sorted(
                    folders,
                    key=lambda item: self._folder_arrange_key(
                        item, mode, item_to_task
                    ),
                    reverse=reversed_order,
                )
            if folders != ordered_folders:
                detached = [
                    self.tree.takeTopLevelItem(0)
                    for _ in range(self.tree.topLevelItemCount())
                ]
                del detached
                self.tree.addTopLevelItems(ordered_folders)
        finally:
            # Re-select the same rows after a reorder so sorting does not throw
            # away the user's highlight.
            folders_after = [
                self.tree.topLevelItem(i)
                for i in range(self.tree.topLevelItemCount())
            ]
            for folder in folders_after:
                entries = [folder] + [folder.child(i) for i in range(folder.childCount())]
                for item in entries:
                    if id(item) in selected_ids:
                        item.setSelected(True)
                    if id(item) == current_id:
                        self.tree.setCurrentItem(item)
            self.tree.setUpdatesEnabled(True)
            self.tree.blockSignals(False)

    def refresh_browser_health(self, show=False):
        candidates, problems = browser_status()
        needs_repair = bool(problems or not candidates)
        if needs_repair and not hasattr(self, "browser_warning"):
            self.browser_warning = QPushButton("Browser needs attention · Repair instructions")
            self.browser_warning.clicked.connect(lambda: self.refresh_browser_health(True))
            self.statusBar().addPermanentWidget(self.browser_warning)
        if hasattr(self, "browser_warning"):
            self.browser_warning.setVisible(needs_repair)
        if show:
            QMessageBox.information(self, "Browser Health", browser_health_report(candidates, problems))

    def manage_queue(self):
        if not self.tasks:
            self.statusBar().showMessage("Add downloads before managing the queue.", 5000)
            return
        dialog = QueueManager(self)
        try:
            if not dialog.exec():
                return
            ordered = dialog.ordered_tasks(self.tasks)
            if ordered is None:
                QMessageBox.information(self, "Manage Queue",
                                        "The queue changed. Reopen Manage Queue to reorder it.")
                return
            self.tasks = ordered
            self.disable_arrangement()
            self.apply_queue_filter()
            self.trigger_history_save()
        finally:
            dialog.deleteLater()

    def _sync_tasks_order_from_tree(self):
        task_by_item = {
            id(task.tree_item): task for task in self.tasks if task.tree_item
        }
        ordered = []
        for i in range(self.tree.topLevelItemCount()):
            folder = self.tree.topLevelItem(i)
            for j in range(folder.childCount()):
                task = task_by_item.get(id(folder.child(j)))
                if task is not None:
                    ordered.append(task)
        placed = {id(task) for task in ordered}
        ordered.extend(task for task in self.tasks if id(task) not in placed)
        self.tasks = ordered

    def _on_tree_order_changed(self):
        self._sync_tasks_order_from_tree()
        # A manual drag establishes the order the user wants; leave auto-sort
        # so the next status tick cannot undo it.
        if self.settings.get("arrange_by", "Folder") != "None":
            self.settings["arrange_by"] = "None"
            self.settings["arrange_reversed"] = False
            save_settings(self.settings)
            self._clear_arrange_actions()
            self.update_arrange_indicator()
        self.arrange_queue()
        self.trigger_history_save()

    def show_header_menu(self, position):
        header = self.tree.header()
        menu = QMenu(self)
        size_menu = menu.addMenu("Size unit")
        group = QActionGroup(size_menu)
        for unit in SIZE_UNIT_CHOICES:
            act = size_menu.addAction(unit)
            act.setCheckable(True)
            act.setChecked(unit == self.size_unit)
            group.addAction(act)
            act.triggered.connect(lambda _checked=False, u=unit: self.set_size_unit(u))
        menu.exec(header.mapToGlobal(position))

    def set_size_unit(self, unit):
        self.size_unit = unit
        self.settings["size_unit"] = unit
        save_settings(self.settings)
        self.update_ui()

    def get_or_create_batch_item(self, folder_name, directory):
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item.data(0, BATCH_PATH_ROLE) == directory:
                return item

        batch_item = BatchItem(self.tree)
        batch_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        batch_item.setText(0, folder_name)
        batch_item.setData(0, BATCH_PATH_ROLE, directory)
        batch_item.setToolTip(0, directory)
        batch_item.setCheckState(1, Qt.CheckState.Unchecked)
        batch_item.setExpanded(True)
        return batch_item

    def open_selected_folder(self, folder_path=None):
        if not folder_path:
            tasks = self.get_selected_tasks()
            if not tasks:
                return
            folder_path = tasks[0].save_dir
        folder_path = os.path.abspath(folder_path)
        if not os.path.isdir(folder_path):
            QMessageBox.information(self, "Folder Not Found", f"The folder does not exist yet:\n{folder_path}")
            return

        url = QUrl.fromLocalFile(folder_path)
        def open_default():
            if not QDesktopServices.openUrl(url):
                QMessageBox.warning(self, "Open Folder", f"Could not open folder:\n{folder_path}")

        # Ask the desktop session to open the directory with its own settings.
        # A file manager spawned by a packaged app can inherit its Qt theme.
        linux = sys.platform.startswith("linux")
        sandbox = linux and (bool(os.environ.get("FLATPAK_ID")) or os.path.isfile("/.flatpak-info"))
        # In Flatpak the runtime's xdg-open delegates to the host portal.
        opener = shutil.which("xdg-open" if sandbox else "busctl") if linux else None
        if not opener:
            open_default()
            return
        proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        if getattr(sys, "frozen", False):
            if env.contains("LD_LIBRARY_PATH_ORIG"):
                env.insert("LD_LIBRARY_PATH", env.value("LD_LIBRARY_PATH_ORIG"))
            else:
                env.remove("LD_LIBRARY_PATH")
        proc.setProcessEnvironment(env)

        def finished(code, status):
            proc.deleteLater()
            if code or status != QProcess.ExitStatus.NormalExit:
                open_default()

        def failed(error):
            if error == QProcess.ProcessError.FailedToStart:
                proc.deleteLater()
                open_default()

        proc.finished.connect(finished)
        proc.errorOccurred.connect(failed)
        if sandbox:
            proc.start(opener, [folder_path])
            return
        proc.start(opener, ["--user", "--timeout=3s", "call", "org.freedesktop.FileManager1",
                            "/org/freedesktop/FileManager1", "org.freedesktop.FileManager1",
                            "ShowFolders", "ass", "1", bytes(url.toEncoded()).decode("ascii"), ""])

    def trigger_history_save(self):
        QMetaObject.invokeMethod(self._history_save_timer, "start", Qt.ConnectionType.QueuedConnection, Q_ARG(int, 500))

    def add_task_to_ui(self, task):
        batch_item = self.get_or_create_batch_item(task.folder_name, task.save_dir)
        
        child_item = QTreeWidgetItem(batch_item)
        child_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        
        child_item.setText(0, task.filename)
        label = source_label(task.link)
        child_item.setText(SOURCE_COL, label)
        child_item.setToolTip(SOURCE_COL, f"Source: {label}")

        check_state = Qt.CheckState.Checked if task.is_selected else Qt.CheckState.Unchecked
        child_item.setCheckState(1, check_state)
        
        child_item.setText(2, task.status)
        child_item.setText(3, "0%")
        child_item.setText(4, "-")
        child_item.setText(5, "-")
        child_item.setText(6, "-")
        
        task.tree_item = child_item
        
        if task not in self.tasks:
            if task.status == "Queued":
                self.extracted_folders.discard(task.save_dir)
            self.tasks.append(task)
            self.trigger_history_save()
        if self.queue_filter.is_active():
            # New rows follow the active filter immediately (and refresh the
            # counts); with no filter there is nothing to do.
            self.apply_queue_filter()

    def copy_selected_direct_link(self):
        """Copy the resolved direct URL of the selected task(s) to the clipboard."""
        links = [getattr(t, "_dl_url", None) for t in self.get_selected_tasks()]
        links = [link for link in links if link]
        if not links:
            QMessageBox.information(
                self, "Direct Link",
                "No direct link has been resolved for the selected task yet.\n"
                "Start the download once so the link is resolved, then copy it.")
            return
        QApplication.clipboard().setText("\n".join(links))

    def copy_all_direct_links(self):
        """Copy every resolved direct URL in the queue, one per line."""
        links = [getattr(t, "_dl_url", None) for t in self.tasks]
        links = [link for link in links if link]
        if not links:
            QMessageBox.information(
                self, "Direct Links",
                "No direct links have been resolved yet. Start a download so "
                "its link is resolved, then copy the links.")
            return
        QApplication.clipboard().setText("\n".join(links))
        QMessageBox.information(
            self, "Direct Links",
            f"Copied {len(links)} direct link(s) to the clipboard.")

    def copy_selected_error_log(self):
        for task in self.get_selected_tasks():
            if "Error" in task.status or task.status == "CAPTCHA Timeout":
                self.copy_error_log(task)
                return
        QMessageBox.information(self, "No Error Selected", "Select a failed task first, then copy its error details.")

    def copy_error_log(self, task):
        QApplication.clipboard().setText(diagnostic_text(task))
        QMessageBox.information(self, "Error Copied",
                                "Selected error copied. Review it before sharing.")

    def load_tasks_from_history(self):
        loaded_tasks = load_history(lambda message: self.statusBar().showMessage(message, 15000))
        for task in loaded_tasks:
            self.add_task_to_ui(task)
            if task.status == "Extracted":
                self.extracted_folders.add(task.save_dir)
            elif task.status == "Extracting...":
                task.status = "Completed"

        # Collapse batches that are already completed on app startup
        for i in range(self.tree.topLevelItemCount()):
            batch_item = self.tree.topLevelItem(i)
            folder_tasks = [t for t in self.tasks if t.save_dir == batch_item.data(0, BATCH_PATH_ROLE)]
            if folder_tasks and all(t.status in ("Completed", "Extracted", "Extract Cancelled") for t in folder_tasks):
                batch_item.setExpanded(False)
            else:
                batch_item.setExpanded(True)

    def import_links_from_file(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Import Links", "",
            "Link Files (*.txt *.dlc *.html *.htm *.json *.csv *.url);;Text Files (*.txt);;"
            "DLC Containers (*.dlc);;All Files (*)")
        if not file_path:
            return
        if not file_path.lower().endswith(".txt"):
            # DLC, HTML, anything else: detect the format and queue the links.
            self.import_files([file_path])
            return
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()
                self._append_links(content)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to read file:\n{e}")

    def import_dlc_from_file(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Import DLC Container", "", "DLC Containers (*.dlc);;All Files (*)")
        if file_path:
            self.import_files([file_path])

    def dragEnterEvent(self, event):
        if any(os.path.isfile(u.toLocalFile()) for u in event.mimeData().urls()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls()]
        paths = [p for p in paths if os.path.isfile(p)]
        if paths:
            event.acceptProposedAction()
            self.import_files(paths)

    def import_files(self, paths):
        """Read link files off the GUI thread (a DLC asks JDownloader's key
        service over the network), then queue the links in _on_links_loaded."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)

        def worker():
            packages, errors = [], []
            for path in paths:
                try:
                    packages.extend(linkfiles.extract_from_file(path))
                except linkfiles.LinkFileError as e:
                    errors.append(str(e))
                except Exception as e:
                    logging.error("Link file import failed", exc_info=True)
                    errors.append(f"{os.path.basename(path)}: {e}")
            self._links_loaded.emit(packages, errors)

        threading.Thread(target=worker, daemon=True).start()

    def _suggest_folder_name(self, link):
        """Folder name guessed from a download link's file name."""
        try:
            filename = filename_from_link(link) or ""
        except Exception:
            filename = ""
        match = re.search(r'(.*?)(\.part\d+\.rar|\.rar)$', filename, re.IGNORECASE)
        if match:
            suggested = match.group(1).strip('._-')
        else:
            suggested = filename.rsplit('.', 1)[0]
        # Drop a site-name marker such as `_--_example-host.example` from the name.
        suggested = re.sub(r'_+-_+[^_\s]+\.[A-Za-z]{2,}', '', suggested)
        return suggested.replace('_--_', ' ').replace('_', ' ').strip()

    def _on_links_loaded(self, packages, errors):
        QApplication.restoreOverrideCursor()
        if not packages:
            QMessageBox.warning(self, "Import Links", "\n".join(errors) or "No links found.")
            return

        save_dir = download_directory(self.dir_input.text())
        existing = {t.link for t in self.tasks}

        def folder_for(name, urls):
            return dlc_mod.safe_folder_name(
                name or self._suggest_folder_name(urls[0]), "Imported Links")

        # One package: let the user confirm/rename the folder, like Add to Queue.
        # Several: each keeps its own (package or guessed) name, no prompts.
        if len(packages) == 1:
            name, urls = packages[0]
            folder_name, ok = QInputDialog.getText(
                self, "Batch Folder Name",
                f"Found {len(urls)} link(s). Enter a folder name for these files:",
                QLineEdit.EchoMode.Normal, folder_for(name, urls))
            if not ok or not folder_name.strip():
                return
            packages = [(folder_name.strip(), urls)]

        added = skipped = 0
        for name, urls in packages:
            folder_name = folder_for(name, urls)
            for link in urls:
                if not link.startswith("http") or link in existing:
                    skipped += 1
                    continue
                existing.add(link)
                self.add_task_to_ui(DownloadTask(link, save_dir, folder_name))
                added += 1
        msg = f"{added} link(s) added to the queue"
        if skipped:
            msg += f", {skipped} skipped (already queued)"
        msg += "."
        if errors:
            msg += "\n\nCouldn't read:\n" + "\n".join(errors)
        QMessageBox.information(self, "Import Links", msg)

    def open_github_link(self):
        QDesktopServices.openUrl(QUrl("https://github.com/NasirA1991/PlatinumSpoon"))

    def open_contact_link(self):
        QDesktopServices.openUrl(QUrl("https://github.com/NasirA1991/PlatinumSpoon/issues"))

    def show_contributing_dialog(self):
        html = (
            f"<h3>Contributing to {APP_NAME}</h3>"
            "<p>Contributions are welcome. The full guide is in the "
            "<a href='https://github.com/NasirA1991/PlatinumSpoon/blob/main/CONTRIBUTING.md'>"
            "CONTRIBUTING.md</a> file.</p>"
            "<p><b>Quick rules:</b></p>"
            "<ul>"
            "<li>Branch off <code>main</code> and open a pull request.</li>"
            "<li>Carefully test your changes before submitting.</li>"
            "<li>Report bugs via the "
            "<a href='https://github.com/NasirA1991/PlatinumSpoon/issues'>GitHub Issues</a> tab.</li>"
            "</ul>"
        )
        ButtonlessInfoDialog("Contributing Guide", html, self).exec()

    def show_about_dialog(self):
        html = (
            f"<h3>{APP_DISPLAY_NAME}</h3>"
            "<p>A fast bulk downloader for supported file hosts and direct links.</p>"
            "<p>Community-maintained and licensed under the GNU GPLv3.</p>"
            "<h4>What's new in this release</h4>"
            "<ul>"
            "<li>Additional themes, close-to-tray, desktop notifications, "
            "Start with Windows and optional auto-shutdown.</li>"
            "<li>Reversible column sorting, drag-and-drop queue reordering and "
            "safer row selection.</li>"
            "<li>Web page link scanner, DLC import, size units and an in-app "
            "changelog viewer.</li>"
            "<li>More reliable browser solving, verified resume sizes and "
            "broader browser detection.</li>"
            "<li>See the release page for available Windows, macOS and Linux downloads.</li>"
            "</ul>"
            "<p>"
            "<a href='https://github.com/NasirA1991/PlatinumSpoon'>GitHub repository</a>"
            " &nbsp;&middot;&nbsp; "
            "<a href='https://github.com/NasirA1991/PlatinumSpoon/issues'>Report an issue</a>"
            " &nbsp;&middot;&nbsp; "
            "<a href='https://github.com/NasirA1991/PlatinumSpoon/blob/main/CHANGELOG.md'>Full changelog</a>"
            "</p>"
        )
        ButtonlessInfoDialog(f"About {APP_NAME}", html, self).exec()

    def show_changelog_dialog(self):
        ChangelogDialog(self.base_dir, self).exec()

    def show_warning_dialog(self):
        WarningDialog(self.settings, self).exec()

    def manual_update_check(self):
        self.manual_checker = UpdateCheckerThread(APP_VERSION, GITHUB_REPO, get_settings_path(), force=True)
        self.manual_checker.update_available.connect(self.prompt_update)
        self.manual_checker.check_finished.connect(self.update_last_check_time)
        self.manual_checker.no_update_found.connect(lambda: QMessageBox.information(self, "Up to date", "You are already using the latest version of PlatinumSpoon!"))
        self.manual_checker.error_checking.connect(lambda err: QMessageBox.warning(self, "Update Check Failed", f"Could not check for updates:\n{err}"))
        self.manual_checker.start()
        
    def update_last_check_time(self, timestamp):
        self.settings["last_update_check"] = timestamp
        save_settings(self.settings)
        self.settings = load_settings()
        
    def prompt_update(self, version, changelog, download_url):
        can_self_update = (
            sys.platform == "win32"
            and hasattr(sys, "frozen")
            and bool(download_url)
            and download_url.lower().split("?")[0].endswith(".zip")
        )
        if not can_self_update:
            self._prompt_release_page_update(version, changelog, download_url)
            return

        current_exe_dir = os.path.dirname(sys.executable)
        test_file = os.path.join(current_exe_dir, ".update_test_permission")
        try:
            with open(test_file, 'w') as f:
                f.write("test")
            os.remove(test_file)
        except PermissionError:
            QMessageBox.warning(
                self, "Update Available (Admin Required)",
                f"Version {version} is available!\n\n"
                f"However, PlatinumSpoon is located in a protected folder:\n{current_exe_dir}\n\n"
                "Please run PlatinumSpoon as Administrator to update automatically, or move it to a normal folder like Downloads or Desktop."
            )
            return
        except Exception:
            pass
            
        # Don't queue the same version twice — but re-offer if the previous try
        # failed/was cancelled, or its downloaded file is gone.
        for t in self.tasks:
            if (getattr(t, "is_update", False) and t.update_version == version
                    and t.status not in ("Error", "Cancelled")
                    and os.path.exists(t.filepath)):
                return

        # Add the update to the normal download queue so it downloads through the
        # proven engine (pause/resume/Range-resume) instead of a fragile modal
        # downloader. The user starts it like any other task; on completion it
        # offers to install now or on next launch.
        task = self._make_update_task(version, download_url)
        self.add_task_to_ui(task)

        dialog = QDialog(self)
        dialog.setWindowTitle(f"Update Available: {version}")
        dialog.setMinimumWidth(500)

        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(f"<b>A new version ({version}) is available!</b>"))
        layout.addWidget(QLabel(
            f'Added to your download queue as "<b>{task.folder_name}</b>". '
            "Start it now or later — you can pause and resume it like any "
            "other download."))

        text_edit = QTextEdit()
        text_edit.setReadOnly(True)
        text_edit.setMarkdown(changelog)
        layout.addWidget(text_edit)

        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.No)
        btn_box.button(QDialogButtonBox.StandardButton.Yes).setText("Start download now")
        btn_box.button(QDialogButtonBox.StandardButton.No).setText("I'll start it later")
        btn_box.accepted.connect(dialog.accept)
        btn_box.rejected.connect(dialog.reject)
        layout.addWidget(btn_box)

        if dialog.exec() == QDialog.DialogCode.Accepted:
            task.status = "Pending"
            task.error_message = ""
            task.cancel_flag = False
            task.pause_flag = False
            self.watch_for_auto_shutdown(task)

    def _prompt_release_page_update(self, version, changelog, release_url):
        """Show an update notice for packages that can't self-update."""
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Update Available: {version}")
        dialog.setMinimumWidth(520)

        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(f"<b>A new version ({version}) is available!</b>"))
        info = QLabel(
            "Automatic in-app installation is available in the Windows build. "
            "Download the package for your platform from the release page."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        text_edit = QTextEdit()
        text_edit.setReadOnly(True)
        text_edit.setMarkdown(changelog or "No changelog provided.")
        layout.addWidget(text_edit)

        btn_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Open
            | QDialogButtonBox.StandardButton.Close)
        open_btn = btn_box.button(QDialogButtonBox.StandardButton.Open)
        open_btn.setText("Open Releases Page")
        close_btn = btn_box.button(QDialogButtonBox.StandardButton.Close)
        close_btn.setText("Later")

        def open_release_page():
            if release_url:
                QDesktopServices.openUrl(QUrl(release_url))
            dialog.accept()

        open_btn.clicked.connect(open_release_page)
        close_btn.clicked.connect(dialog.reject)
        layout.addWidget(btn_box)
        dialog.exec()
            
    def _apply_downloaded_update(self, zip_path, version=None):
        if self._verifying_update:
            return
        self._verifying_update = True
        self.statusBar().showMessage("Verifying update…")

        def verify():
            folder = ""
            try:
                folder = tempfile.mkdtemp(prefix="platinumspoon_extract_")
                extract_verified_update(GITHUB_REPO, version, zip_path, folder)
            except Exception as exc:
                if folder:
                    shutil.rmtree(folder, ignore_errors=True)
                self._update_verified.emit(zip_path, "", str(exc))
            else:
                self._update_verified.emit(zip_path, folder, "")

        threading.Thread(target=verify, daemon=True).start()

    def _finish_verified_update(self, zip_path, extract_dir, error):
        self._verifying_update = False
        self.statusBar().clearMessage()
        if error:
            QMessageBox.critical(self, "Update verification failed", error)
            return
        self.settings.pop("pending_update", None)
        save_settings(self.settings)
        if extract_dir:
            try:
                new_app_dir = None
                for root, _, files in os.walk(extract_dir):
                    if any(file.lower() == "platinumspoon.exe" for file in files):
                        new_app_dir = root
                        break

                if not new_app_dir:
                    raise Exception("Could not find PlatinumSpoon.exe inside the downloaded zip.")

                internal_dir = os.path.join(new_app_dir, "_internal")
                has_curl_metadata = os.path.isdir(internal_dir) and any(
                    entry.startswith("curl_cffi-")
                    and entry.endswith(".dist-info")
                    and os.path.isfile(os.path.join(internal_dir, entry, "METADATA"))
                    for entry in os.listdir(internal_dir)
                )
                if not has_curl_metadata:
                    raise Exception(
                        "The downloaded release is incomplete: curl_cffi metadata is missing. "
                        "Please download the complete PlatinumSpoon folder ZIP."
                    )
                    
                current_exe = sys.executable
                current_exe_name = os.path.basename(current_exe)
                current_app_dir = os.path.dirname(current_exe)
                
                if not current_exe_name.lower().startswith("platinumspoon"):
                    msg_box = QMessageBox(self)
                    msg_box.setWindowTitle("Update Downloaded (Manual Action Required)")
                    msg_box.setText(
                        f"The update has been downloaded and extracted to:\n{extract_dir}\n\n"
                        "Because you are running PlatinumSpoon from a differently named executable or script, "
                        "the automatic replacement was aborted to keep you safe."
                    )
                    
                    copy_btn = msg_box.addButton("Copy Directory Path", QMessageBox.ButtonRole.ActionRole)
                    ok_btn = msg_box.addButton(QMessageBox.StandardButton.Ok)
                    msg_box.setDefaultButton(ok_btn)
                    
                    msg_box.exec()
                    
                    if msg_box.clickedButton() == copy_btn:
                        QApplication.clipboard().setText(extract_dir)
                        QMessageBox.information(self, "Copied", "Directory path copied to clipboard.")
                        
                    return
                
                save_history(self.tasks)
                save_settings(self.settings)

                bat_path = os.path.join(tempfile.gettempdir(), f"platinumspoon_update_{int(time.time())}.bat")
                backup_app_dir = current_app_dir + ".previous"
                success_marker = os.path.join(tempfile.gettempdir(), f"platinumspoon_update_success_{int(time.time())}.marker")
                with open(bat_path, 'w') as bat:
                    bat.write('@echo off\n')
                    bat.write('echo Updating PlatinumSpoon...\n')
                    bat.write('set PYINSTALLER_RESET_ENVIRONMENT=1\n')
                    bat.write('set _MEIPASS=\n')
                    bat.write('set _MEIPASS2=\n')
                    bat.write(f'del /f /q "{success_marker}" > nul 2>&1\n')
                    bat.write(f'if exist "{backup_app_dir}" rmdir /s /q "{backup_app_dir}"\n')
                    bat.write(':wait_for_exit\n')
                    bat.write(f'move "{current_app_dir}" "{backup_app_dir}" > nul 2>&1\n')
                    bat.write('if not errorlevel 1 goto install\n')
                    bat.write('timeout /t 1 /nobreak > nul\n')
                    bat.write('goto wait_for_exit\n')
                    bat.write(':install\n')
                    bat.write(f'robocopy "{new_app_dir}" "{current_app_dir}" /E /COPY:DAT /R:3 /W:1 > nul\n')
                    bat.write('if errorlevel 8 goto rollback\n')
                    bat.write(f'set "PLATINUMSPOON_UPDATE_SUCCESS_MARKER={success_marker}"\n')
                    bat.write(f'start "" "{current_exe}"\n')
                    bat.write('for /l %%i in (1,1,30) do (\n')
                    bat.write(f'    if exist "{success_marker}" goto success\n')
                    bat.write('    timeout /t 1 /nobreak > nul\n')
                    bat.write(')\n')
                    bat.write(':rollback\n')
                    bat.write(f'if exist "{current_app_dir}" rmdir /s /q "{current_app_dir}"\n')
                    bat.write(f'move "{backup_app_dir}" "{current_app_dir}" > nul 2>&1\n')
                    bat.write(f'if exist "{current_exe}" start "" "{current_exe}"\n')
                    bat.write('goto cleanup\n')
                    bat.write(':success\n')
                    bat.write(f'rmdir /s /q "{backup_app_dir}" > nul 2>&1\n')
                    bat.write(':cleanup\n')
                    bat.write(f'del /f /q "{success_marker}" > nul 2>&1\n')
                    bat.write(f'rmdir /s /q "{extract_dir}" > nul 2>&1\n')
                    bat.write(f'del /q "{zip_path}" > nul 2>&1\n')
                    bat.write('del "%~f0"\n')
                
                CREATE_NO_WINDOW = 0x08000000
                subprocess.Popen(
                    ["cmd.exe", "/c", bat_path],
                    creationflags=CREATE_NO_WINDOW,
                    close_fds=True,
                    # The updater must not retain the app directory as its working directory,
                    # or Windows will prevent the batch file from renaming that directory.
                    cwd=tempfile.gettempdir(),
                )
                
                QApplication.quit()
                sys.exit(0)
                
            except Exception as e:
                QMessageBox.critical(self, "Update Failed", f"Failed to apply the update:\n{str(e)}")
        else:
            QMessageBox.warning(
                self, "Update",
                "The downloaded update file is missing. Please download it again.")

    def _make_update_task(self, version, download_url):
        # Download to the visible Save-To directory, like every other download,
        # so the user can find it (and it persists for an install-on-next-open).
        base_dir = download_directory(self.dir_input.text())
        task = DownloadTask(download_url, base_dir, f"PlatinumSpoon Update {version}")
        task.is_update = True
        task.update_version = version
        task.is_selected = True
        return task

    def _check_update_task_done(self):
        """When a queued update download finishes, offer to install it. Skips a
        version already deferred to next-open so it isn't prompted twice."""
        pending_v = (self.settings.get("pending_update") or {}).get("version")
        for t in self.tasks:
            if (t.uid not in self.workers and getattr(t, "is_update", False) and t.status == "Completed"
                    and not t.install_handled
                    and t.update_version != pending_v
                    and os.path.exists(t.filepath)):
                t.install_handled = True
                # Save now, not debounced: "Install now" quits the app.
                save_history(self.tasks)
                self._prompt_install(t)

    def install_selected_update(self):
        """Context menu: install a downloaded update the user put off earlier."""
        for t in self.get_selected_tasks():
            if t.is_update and t.status == "Completed" and os.path.exists(t.filepath):
                self._prompt_install(t)
                return
        QMessageBox.information(
            self, "No Update Selected",
            "Select a completed PlatinumSpoon update download first.")

    def _prompt_install(self, task):
        box = QMessageBox(self)
        box.setWindowTitle("Update Downloaded")
        box.setText(
            f"PlatinumSpoon {task.update_version} has finished downloading.\n\n"
            "Install it now (the app will restart), or on the next launch?")
        now_btn = box.addButton("Install now", QMessageBox.ButtonRole.AcceptRole)
        later_btn = box.addButton("Install on next open", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Not yet", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(now_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked == now_btn:
            self._apply_downloaded_update(task.filepath, task.update_version)
        elif clicked == later_btn:
            self.settings["pending_update"] = {
                "zip": task.filepath, "version": task.update_version}
            save_settings(self.settings)
            QMessageBox.information(
                self, "Update Scheduled",
                f"PlatinumSpoon {task.update_version} will be installed the next "
                "time you open the app.")

    def _check_pending_update(self):
        """On startup, offer to install an update that was deferred earlier."""
        pending = self.settings.get("pending_update")
        if not pending:
            return
        zip_path, version = pending.get("zip"), pending.get("version")
        if not zip_path or not os.path.exists(zip_path):
            self.settings.pop("pending_update", None)
            save_settings(self.settings)
            return
        reply = QMessageBox.question(
            self, "Install Update",
            f"PlatinumSpoon {version} was downloaded earlier and is ready to "
            "install.\n\nInstall it now? The app will restart.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            self._apply_downloaded_update(zip_path, version)
        # If No, keep pending_update so it asks again next open.

    def open_settings_dialog(self):
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec():
            updated_settings = dialog.get_updated_settings()
            old_startup = self.settings.get("start_with_windows", False)
            new_startup = updated_settings.get("start_with_windows", False)
            if sys.platform == "win32" and (old_startup != new_startup or new_startup):
                startup_ok, startup_error = set_start_with_windows(new_startup)
                if not startup_ok:
                    updated_settings["start_with_windows"] = old_startup
                    QMessageBox.warning(
                        self,
                        "Start with Windows",
                        f"{APP_NAME} could not update the Windows startup setting.\n\n"
                        f"{startup_error}"
                    )
            # Merge (not replace) so keys the dialog doesn't manage — e.g. the
            # off-peak "schedule" — are preserved.
            updated_settings.pop("last_update_check", None)
            self.settings.pop("bandwidth_limit", None)
            self.settings.update(updated_settings)
            self.limiter.set_rate(bandwidth_bytes(self.settings))
            save_settings(self.settings)
            self.switch_theme(self.settings.get("theme", "Dark"))
            self.max_workers = self.settings.get("max_workers", 3)
            new_timeout = self.settings.get("captcha_timeout", 10)
            self.turnstile_solver.TOKEN_TIMEOUT = new_timeout
            self.turnstile_solver.show_window = self.settings.get("show_solver_browser", False)
            default_dir = self.settings.get(
                "default_save_dir", download_directory())
            self.dir_input.setText(default_dir)
            self.extract_checkbox.setChecked(
                self.settings.get("extract_after_download", False))

            tray_available = QSystemTrayIcon.isSystemTrayAvailable()
            if self.settings.get("close_to_tray", False) and tray_available:
                self.tray_icon.show()
            else:
                self.tray_icon.hide()
            if self.settings.get("close_to_tray", False) and not tray_available:
                QMessageBox.information(
                    self,
                    "System Tray Unavailable",
                    "This desktop does not provide a system tray, so PlatinumSpoon "
                    "will still exit when the window is closed."
                )

    def open_statistics_dialog(self):
        with self._notification_lock:
            stats = dict(self.user_stats)
        StatisticsDialog(stats, self).exec()

    def backup_settings_and_stats(self):
        default_path = os.path.join(
            os.path.expanduser("~"),
            time.strftime("PlatinumSpoon-backup-%Y%m%d-%H%M.json"),
        )
        path, _ = QFileDialog.getSaveFileName(
            self, "Back Up Settings & Stats", default_path,
            "JSON backup (*.json);;All files (*)")
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        with self._notification_lock:
            stats = dict(self.user_stats)
        try:
            user_stats.write_backup(
                path, self.settings, stats, app_version=APP_DISPLAY_NAME)
        except Exception as e:
            QMessageBox.critical(
                self, "Backup Failed", f"Could not save the backup:\n{e}")
        else:
            QMessageBox.information(
                self, "Backup Saved",
                f"Settings and statistics were saved to:\n{path}")

    def restore_settings_and_stats(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Restore Backup", os.path.expanduser("~"),
            "JSON backup (*.json);;All files (*)")
        if not path:
            return False
        try:
            restored_settings, restored_stats = user_stats.read_backup(path)
        except Exception as e:
            QMessageBox.critical(
                self, "Restore Failed", f"Could not restore the backup:\n{e}")
            return False
        reply = QMessageBox.question(
            self, "Restore Backup",
            "Replace the current settings and download statistics with this backup?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return False

        new_settings = {**self.settings, **restored_settings}
        if "bandwidth_limit" in restored_settings or "bandwidth_limit_bytes" in restored_settings:
            new_settings["bandwidth_limit_bytes"] = bandwidth_bytes(restored_settings)
            new_settings.pop("bandwidth_limit", None)
        try:
            with self._notification_lock:
                user_stats.persist_restore(get_settings_path(), get_stats_path(),
                                           new_settings, restored_stats, self.settings)
                self.settings = new_settings
                self.user_stats = restored_stats
        except OSError as exc:
            QMessageBox.critical(self, "Restore Failed", str(exc))
            return False
        self._apply_restored_settings()
        QMessageBox.information(
            self, "Backup Restored",
            "Settings and statistics restored.\n\n"
            "Some changes such as window position may take effect after the next launch.")
        return True

    def _apply_restored_settings(self):
        """Apply the parts of a restored backup that can change live."""
        self.switch_theme(self.settings.get("theme", "Dark"))
        self.max_workers = self.settings.get("max_workers", 3)
        self.limiter.set_rate(bandwidth_bytes(self.settings))
        self.turnstile_solver.TOKEN_TIMEOUT = self.settings.get(
            "captcha_timeout", 10)
        self.turnstile_solver.show_window = self.settings.get(
            "show_solver_browser", False)
        self.dir_input.setText(self.settings.get(
            "default_save_dir", download_directory()))
        self.extract_checkbox.setChecked(
            self.settings.get("extract_after_download", False))
        size_unit = self.settings.get("size_unit", "MB")
        if size_unit in SIZE_UNIT_CHOICES:
            self.size_unit = size_unit

        self.schedule = self.settings.get("schedule") or offpeak.default_schedule()
        self.offpeak_controller.update(self.schedule)
        self._refresh_schedule_indicator()
        self._refresh_wake_task()

        tray_available = QSystemTrayIcon.isSystemTrayAvailable()
        if self.settings.get("close_to_tray", False) and tray_available:
            self.tray_icon.show()
        else:
            self.tray_icon.hide()
        if sys.platform == "win32":
            ok, error = set_start_with_windows(
                bool(self.settings.get("start_with_windows", False)))
            if not ok:
                self.settings["start_with_windows"] = False
                save_settings(self.settings)
                QMessageBox.warning(
                    self, "Start with Windows",
                    f"Could not re-apply the Windows startup setting:\n{error}")
        self.update_ui()

    # ------------------------------------------------------------------
    # Download scheduling
    # ------------------------------------------------------------------
    def open_queue_scheduler(self):
        """File menu: schedule the whole queue."""
        self._open_scheduler(targets=None, scope_label="entire queue")

    def schedule_selected_downloads(self):
        """Right-click: schedule only the selected download(s)."""
        tasks = self.get_selected_tasks()
        if not tasks:
            QMessageBox.information(self, "No Selection",
                                    "Select one or more downloads to schedule.")
            return
        uids = [t.uid for t in tasks]
        label = (f"{len(tasks)} selected download(s)" if len(tasks) != 1
                 else os.path.basename(tasks[0].filename))
        self._open_scheduler(targets=uids, scope_label=label)

    def _open_scheduler(self, targets, scope_label):
        dialog = DownloadSchedulerDialog(self.schedule, scope_label, self)
        if not dialog.exec():
            return
        self.schedule = dialog.get_schedule()
        # None => whole queue; a list of task uids => only those downloads.
        self.schedule["targets"] = targets
        self.settings["schedule"] = self.schedule
        save_settings(self.settings)
        self.offpeak_controller.update(self.schedule)

        # (Un)register the Windows wake timer to match the saved settings.
        if self.schedule.get("enabled") and self.schedule.get("wake_timer"):
            executable, arguments = self._launch_command()
            ok, msg = offpeak.register_wake_task(self.schedule, executable, arguments)
            title = "Wake Timer" if ok else "Wake Timer Unavailable"
            (QMessageBox.information if ok else QMessageBox.warning)(self, title, msg)
        else:
            offpeak.unregister_wake_task()

        self._refresh_schedule_indicator()

    def _refresh_wake_task(self):
        """On startup, re-register an enabled wake task so it uses the current
        launch command (e.g. --background); older tasks were only updated when
        the schedule dialog was saved. Silent and off the UI thread (PowerShell
        is slow); Register-ScheduledTask -Force replaces the task in place."""
        if sys.platform != "win32":
            return
        if not (self.schedule.get("enabled") and self.schedule.get("wake_timer")):
            return
        sched = dict(self.schedule)
        executable, arguments = self._launch_command()

        def worker():
            ok, msg = offpeak.register_wake_task(sched, executable, arguments)
            if not ok:
                logging.error("Could not refresh the wake timer task: %s", msg)

        threading.Thread(target=worker, daemon=True).start()

    def _refresh_schedule_indicator(self):
        """Alt C: compact dot. Hidden when disabled; hover shows the full text."""
        text = offpeak.describe_schedule(self.schedule)
        try:
            window_active = bool(self.offpeak_controller._active)
        except Exception:
            window_active = False
        start = self.schedule.get("start", "") if isinstance(self.schedule, dict) else ""
        self.schedule_dot.set_state(text, window_active=window_active, start_hhmm=start)

    def _scheduled_tasks(self):
        """Tasks the active schedule targets: all, or only the chosen uids."""
        targets = self.schedule.get("targets")
        if not targets:
            return list(self.tasks)
        targets = set(targets)
        return [t for t in self.tasks if t.uid in targets]

    def _launch_command(self):
        """Executable + argument string used by the wake task to relaunch the app."""
        if getattr(sys, "frozen", False):
            return sys.executable, "--background"
        return sys.executable, f'"{os.path.abspath(__file__)}" --background'

    def _task_key(self, task):
        # Stable uid, not link: two tasks can share a link (re-added/duplicate),
        # which would collide in the session's byte/completion accounting.
        return task.uid

    def scheduler_tick(self):
        now = _dt.datetime.now()
        if self.offpeak_session is not None:
            global_speed = sum(
                t.speed for t in self.tasks if t.status == "Downloading")
            self.offpeak_session.sample_speed(global_speed)
        edge = self.offpeak_controller.poll(now)
        if edge == "open":
            self._offpeak_open(now)
        elif edge == "close":
            self._offpeak_close(now)
        # Keep the dot's green/blue tint in sync with the controller's
        # active edge without cluttering the header.
        if edge is not None:
            self._refresh_schedule_indicator()

    def _offpeak_open(self, now):
        # Let each actual download report connectivity errors. An unrelated
        # public address may be unreachable even on a working network.
        if self.schedule.get("keep_awake", True):
            offpeak.prevent_sleep()

        scheduled = self._scheduled_tasks()
        session = offpeak.OffPeakSession(now)
        for task in scheduled:
            key = self._task_key(task)
            session.snapshot[key] = task.downloaded_bytes
            if task.status in ("Completed", "Extracted", "Extract Cancelled"):
                session.completed_before.add(key)
        self.offpeak_session = session
        self.offpeak_session_uids = {t.uid for t in scheduled}

        started = 0
        for task in scheduled:
            if task.uid not in self.workers and task.status in (
                    "Queued", "Paused", "Error", "CAPTCHA Timeout"):
                task.status = "Pending"
                task.error_message = ""
                task.cancel_flag = False
                task.pause_flag = False
                self.watch_for_auto_shutdown(task)
                started += 1
        logging.info("Download window opened; queued %d task(s).", started)

    def _offpeak_close(self, now):
        offpeak.allow_sleep()
        # Pause only the tasks this window was responsible for.
        uids = getattr(self, "offpeak_session_uids", None)
        for task in self.tasks:
            if uids is not None and task.uid not in uids:
                continue
            self._pause_task(task)

        session = self.offpeak_session
        self.offpeak_session = None
        self.offpeak_session_uids = None
        if session is None:
            return

        scheduled = [t for t in self.tasks if uids is None or t.uid in uids]
        bytes_now = {self._task_key(t): t.downloaded_bytes for t in scheduled}
        completed_now = {self._task_key(t) for t in scheduled
                         if t.status in ("Completed", "Extracted", "Extract Cancelled")}
        summary = offpeak.summarize(session, now, bytes_now, completed_now)
        report_path = offpeak.get_report_path()
        report_saved = offpeak.append_report(summary, report_path)
        if not report_saved:
            logging.warning("Failed to append off-peak report to %s", report_path)
        logging.info("Scheduled download window closed; %s", summary)
        self._show_offpeak_summary(summary, report_path if report_saved else None)

    def _show_offpeak_summary(self, summary, report_path):
        gb = summary["bytes_downloaded"] / (1024 ** 3)
        mins = summary["duration_seconds"] / 60
        report_line = (f"<i>Report appended to {report_path}</i>" if report_path
                       else "<i>Note: the report file could not be written.</i>")
        text = (
            f"<b>Scheduled download window finished.</b><br><br>"
            f"Files completed: <b>{summary['files_completed']}</b><br>"
            f"Downloaded: <b>{gb:.2f} GB</b><br>"
            f"Active duration: <b>{mins:.0f} min</b><br>"
            f"Average speed: <b>{summary['avg_speed_mbps']:.2f} MB/s</b><br>"
            f"Peak speed: <b>{summary['peak_speed_mbps']:.2f} MB/s</b><br><br>"
            f"{report_line}"
        )
        QMessageBox.information(self, "Download Scheduler — Summary", text)

    def browse_dir(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Save Directory", self.dir_input.text())
        if folder:
            self.dir_input.setText(os.path.abspath(folder))

    def paste_from_clipboard(self):
        self._paste_links(QApplication.clipboard().mimeData())

    def _paste_links(self, mime_data):
        if mime_data is None:
            return

        text = ""
        if mime_data.hasHtml():
            # If the clipboard contains HTML, extract href links
            html = mime_data.html()
            # Simple regex to find hrefs
            import re
            links = re.findall(r'href=[\'"]?([^\'" >]+)', html)
            if links:
                # Filter out anything that clearly isn't an http link
                text = "\n".join(link for link in links if link.startswith('http'))
        
        # Fallback to plain text if no links were found in HTML or if it's just plain text
        if not text and mime_data.hasText():
            text = mime_data.text()

        if is_paste_url(text.strip()):
            self.scan_web_page(text.strip())
        else:
            self._append_links(text)

    def _append_links(self, text):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines:
            return
        existing = self.text_links.toPlainText().rstrip()
        self.text_links.setPlainText("\n".join(([existing] if existing else []) + lines))
        self.text_links.moveCursor(QTextCursor.MoveOperation.End)

    def scan_web_page(self, url=None):
        """Ask for a page URL, fetch it in the background and list its links."""
        if not isinstance(url, str) or not url:
            default_url = ""
            clipboard = QApplication.clipboard()
            if clipboard:
                match = re.search(r'https?://[^\s"<>]+', clipboard.text() or "")
                if match:
                    default_url = match.group(0).rstrip(".,;)]}'\"")
            url, ok = QInputDialog.getText(
                self, "Scan Web Page", "Web page URL:",
                QLineEdit.EchoMode.Normal, default_url)
            if not ok:
                return
        url = (url or "").strip()
        if not re.match(r"^https?://", url, re.IGNORECASE):
            QMessageBox.warning(
                self, "Invalid URL",
                "Enter a web page address starting with http:// or https://.")
            return
        thread = getattr(self, "scraper_thread", None)
        if thread is not None or self._folder_cancel is not None:
            self.statusBar().showMessage("Finish the current scan or folder import first.", 5000)
            return

        self.scan_webpage_btn.setEnabled(False)
        self.scan_webpage_btn.setText("Scanning...")
        self.scraper_thread = WebpageLinkScraperThread(
            url, self, self.registry, self.turnstile_solver)
        self.scraper_thread.links_found.connect(
            self._queue_paste_links if self.scraper_thread.hosts_only else self._process_scanned_web_links)
        self.scraper_thread.scrape_failed.connect(self._on_web_scan_failed)
        self.scraper_thread.finished.connect(self._reset_web_scan_button)
        self.scraper_thread.start()

    def _queue_paste_links(self, links):
        if not links:
            self._process_scanned_web_links([])
            return
        save_dir = download_directory(self.dir_input.text())
        existing = {task.link for task in self.tasks}
        fresh = [link for link in dict.fromkeys(links) if link not in existing]
        if not fresh:
            self.statusBar().showMessage("All links from this paste are already queued.", 5000)
            return
        folder = dlc_mod.safe_folder_name(self._suggest_folder_name(fresh[0])[:100], "Paste")
        sources = self._link_sources(fresh)
        files = [(link, None, None, "") for link, provider in sources if provider is None]
        self._queue_files(files, save_dir, folder)
        self.statusBar().showMessage(f"Added {len(files)} files from the paste.", 5000)
        folders = [(link, provider) for link, provider in sources if provider is not None]
        if folders:
            self._read_shared_folders(folders, save_dir, preserve_input=True)

    def _process_scanned_web_links(self, links):
        links = list(dict.fromkeys(links))
        if not links:
            QMessageBox.information(
                self, "Scan Web Page",
                "No supported download links were found on that page.")
            return
        self._append_links("\n".join(links))
        QMessageBox.information(
            self, "Scan Web Page",
            f"Found {len(links)} supported link(s). Review them in the link "
            "box, then press Add to Queue.")

    def _on_web_scan_failed(self, error):
        QMessageBox.warning(
            self, "Web Page Scan Failed",
            f"Could not scan that page:\n{error}")

    def _reset_web_scan_button(self):
        sender = self.sender()
        if sender is not None and sender is not getattr(self, "scraper_thread", None):
            sender.deleteLater()
            return
        self.scan_webpage_btn.setEnabled(True)
        self.scan_webpage_btn.setText("Scan Web Page")
        thread = getattr(self, "scraper_thread", None)
        self.scraper_thread = None
        if thread is not None:
            thread.deleteLater()

    def _read_shared_folders(self, sources, save_dir, *, preserve_input=False):
        if self._folder_cancel is not None:
            return
        cancel = threading.Event()
        self._folder_cancel = cancel
        self._folder_input = None if preserve_input else self.text_links.toPlainText()
        self._folder_save_dir = save_dir
        self.add_btn.setEnabled(False)
        progress = QProgressDialog("Reading shared files…", "Cancel", 0, 0, self)
        progress.setWindowTitle("Import files")
        progress.setMinimumDuration(0)
        progress.canceled.connect(cancel.set)
        self._folder_progress = progress
        progress.show()
        context = WorkerContext(should_cancel=cancel.is_set, browser=self.turnstile_solver)

        def worker():
            rows = []
            title = ""
            skipped = 0
            error = ""
            try:
                for link, provider in sources:
                    context.check_cancelled()
                    if provider is None:
                        rows.append((link, filename_from_link(link), None, ""))
                        continue
                    name, files, omitted = provider.list_files(link, context)
                    skipped += omitted
                    for entry in files:
                        size = entry.size if type(entry.size) is int and entry.size >= 0 else None
                        rows.append((entry.link, dlc_mod.safe_folder_name(entry.name, "download"),
                                     size, entry.folder))
                    if len(sources) == 1:
                        title = name
            except OperationCancelled:
                cancel.set()
            except ProviderError as exc:
                error = str(exc)
            except Exception:
                error = "Could not read the shared files. Check the link and try again."
            self._folder_loaded.emit(rows, title, skipped, error)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_folder_import(self, rows, title, skipped, error):
        cancel = self._folder_cancel
        if cancel is None:
            return
        source_text, save_dir = self._folder_input, self._folder_save_dir
        self._folder_cancel = None
        self._folder_progress.reset()
        self._folder_progress.deleteLater()
        self.add_btn.setEnabled(True)
        if cancel.is_set():
            return
        if error or not rows:
            QMessageBox.warning(self, "Import files", error or "No downloadable files found.")
            return
        suggested = dlc_mod.safe_folder_name(title or rows[0][1].rsplit(".", 1)[0], "Downloads")
        dialog = FolderSelectionDialog(rows, suggested, skipped, self)
        try:
            if not dialog.exec():
                return
            folder = dlc_mod.safe_folder_name(dialog.folder.text(), "Downloads")
            self._queue_files(dialog.selected_rows(), save_dir, folder)
            if self.text_links.toPlainText() == source_text:
                self.text_links.clear()
        finally:
            dialog.deleteLater()

    def _queue_files(self, rows, save_dir, folder):
        directory = os.path.normpath(os.path.join(save_dir, folder))
        existing = {t.link for t in self.tasks if t.save_dir == directory}
        for link, name, size, _ in rows:
            if link in existing:
                continue
            existing.add(link)
            task = DownloadTask(link, save_dir, folder)
            if name:
                task.filename = name
                task.filepath = os.path.join(task.save_dir, name)
            task.total_bytes = size or 0
            self.add_task_to_ui(task)

    def _link_sources(self, links):
        sources = []
        for link in dict.fromkeys(links):
            try:
                provider = self.registry.lookup(link)
            except UnsupportedLink:
                provider = None
            can_list = getattr(provider, "can_list_files", None)
            sources.append((link, provider if can_list and can_list(link) else None))
        return sources

    def add_links(self):
        text = self.text_links.toPlainText().strip()
        if not text:
            return
            
        links = [line.strip().lstrip("- ") for line in text.split('\n') if line.strip() and line.lstrip("- ").startswith('http')]
        if not links:
            return
            
        save_dir = download_directory(self.dir_input.text())
        
        if len(links) == 1 and is_paste_url(links[0]):
            self.scan_web_page(links[0])
            return
        if any(is_paste_url(link) for link in links):
            QMessageBox.information(self, "Scan Web Page", "Paste each private paste link separately.")
            return
        sources = self._link_sources(links)
        if any(provider for _, provider in sources):
            self._read_shared_folders(sources, save_dir)
            return

        suggested_folder = self._suggest_folder_name(links[0])

        folder_name, ok = QInputDialog.getText(
            self, 
            "Batch Folder Name", 
            "Enter a folder name for these files:\n(This groups related files together)",
            QLineEdit.EchoMode.Normal,
            suggested_folder
        )
        
        if not ok or not folder_name.strip():
            return
            
        folder_name = dlc_mod.safe_folder_name(folder_name, "Downloads")

        self._queue_files(((link, None, None, "") for link, _ in sources),
                          save_dir, folder_name)
        self.text_links.clear()

    def toggle_select_all(self):
        # Toggles only rows the current filter shows. Rows hidden by the
        # search or status filter keep their checkmarks untouched.
        all_checked = True
        total_items = 0

        for i in range(self.tree.topLevelItemCount()):
            batch_item = self.tree.topLevelItem(i)
            if batch_item.isHidden():
                continue
            if batch_item.checkState(1) != Qt.CheckState.Checked:
                all_checked = False
            for j in range(batch_item.childCount()):
                child_item = batch_item.child(j)
                if child_item.isHidden():
                    continue
                total_items += 1
                if child_item.checkState(1) != Qt.CheckState.Checked:
                    all_checked = False
                    
        if total_items == 0:
            return
            
        self.is_all_selected = not all_checked
        state = Qt.CheckState.Checked if self.is_all_selected else Qt.CheckState.Unchecked

        for i in range(self.tree.topLevelItemCount()):
            batch_item = self.tree.topLevelItem(i)
            if batch_item.isHidden():
                continue
            batch_item.setCheckState(1, state)
            for j in range(batch_item.childCount()):
                child_item = batch_item.child(j)
                if child_item.isHidden():
                    continue
                child_item.setCheckState(1, state)
                
        for task in self.tasks:
            if self._queue_row_visible(task):
                task.is_selected = self.is_all_selected

    def handle_item_clicked(self, item, col):
        if col == 1:
            state = item.checkState(1)

            if item.parent() is None:
                for i in range(item.childCount()):
                    child = item.child(i)
                    if child.isHidden():
                        # Hidden children keep their checkmark: a filtered
                        # view never silently selects or clears them.
                        continue
                    child.setCheckState(1, state)
                    task = next((t for t in self.tasks if t.tree_item == child), None)
                    if task:
                        task.is_selected = (state == Qt.CheckState.Checked)
            else:
                task = next((t for t in self.tasks if t.tree_item == item), None)
                if task:
                    task.is_selected = (state == Qt.CheckState.Checked)
                    
    def handle_item_selection_changed(self):
        # Row highlighting is visual only. Which downloads are acted on is
        # controlled by the Sel-column checkboxes, so selecting a row must
        # never silently check or uncheck it.
        return

    # --- Live queue search and status filters ------------------------------

    def focus_queue_search(self):
        """Ctrl+F: focus the live search box with its text pre-selected."""
        self.queue_search_input.setFocus()
        self.queue_search_input.selectAll()

    def _on_queue_search_text_changed(self, text):
        self.queue_filter.set_query(text)
        self.apply_queue_filter()

    def _on_queue_status_filter_changed(self, index):
        self.queue_filter.set_bucket(
            self.queue_status_filter.itemData(index))
        self.apply_queue_filter()

    def reset_queue_filters(self):
        """Obvious one-click reset: no search text, All statuses, every row."""
        self.queue_filter.clear()
        # Block the change signals: one clear apply instead of three.
        self.queue_search_input.blockSignals(True)
        self.queue_search_input.clear()
        self.queue_search_input.blockSignals(False)
        self.queue_status_filter.blockSignals(True)
        self.queue_status_filter.setCurrentIndex(0)
        self.queue_status_filter.blockSignals(False)
        self.apply_queue_filter()

    def apply_queue_filter(self):
        """User-driven apply after the search text or status bucket changed.

        Active filter: hide the rows that do not match. Cleared filter: show
        every row again and restore the expansion state from before the
        filter was applied. The queue order never changes here.
        """
        self.tree.setDragEnabled(not self.queue_filter.is_active())
        if self.queue_filter.is_active():
            self._apply_queue_filter_pass(user_driven=True)
        else:
            self._clear_queue_filter_rows()
        self.refresh_queue_filter_counts()

    def _apply_queue_filter_pass(self, user_driven):
        """One visibility pass for the active filter.

        Rows are only (un)hidden; nothing is removed, re-parented or
        reordered, so checkmarks, the queue order and background work are
        untouched while the view is filtered.
        """
        if not hasattr(self, "tree"):
            return
        if self._queue_filter_saved_expansions is None:
            # Remember the expansion state before the first row is hidden so
            # clearing the filter restores exactly what the user had.
            self._queue_filter_saved_expansions = {
                self.tree.topLevelItem(i).data(0, BATCH_PATH_ROLE):
                    self.tree.topLevelItem(i).isExpanded()
                for i in range(self.tree.topLevelItemCount())
            }
        task_by_item = {id(t.tree_item): t for t in self.tasks if t.tree_item}
        shown = 0
        for i in range(self.tree.topLevelItemCount()):
            folder = self.tree.topLevelItem(i)
            folder_was_hidden = folder.isHidden()
            for j in range(folder.childCount()):
                child = folder.child(j)
                task = task_by_item.get(id(child))
                visible = task is not None and self.queue_filter.matches(task)
                if child.isHidden() == visible:
                    child.setHidden(not visible)
                if visible:
                    shown += 1
            # Matching folders keep their matching children; groups with no
            # visible task are hidden entirely.
            folder_visible = any(
                not folder.child(j).isHidden()
                for j in range(folder.childCount())
            )
            if folder.isHidden() == folder_visible:
                folder.setHidden(not folder_visible)
            # Matching folders open so results are seen right away. On a
            # timer tick only a folder that just reappeared opens.
            if folder_visible and (user_driven or folder_was_hidden):
                folder.setExpanded(True)
        self._queue_filter_shown_count = shown

    def _clear_queue_filter_rows(self):
        """Show every row again and restore the pre-filter expansion state."""
        if not hasattr(self, "tree"):
            return
        saved = self._queue_filter_saved_expansions or {}
        for i in range(self.tree.topLevelItemCount()):
            folder = self.tree.topLevelItem(i)
            for j in range(folder.childCount()):
                child = folder.child(j)
                if child.isHidden():
                    child.setHidden(False)
            if folder.isHidden():
                folder.setHidden(False)
            path = folder.data(0, BATCH_PATH_ROLE)
            if path in saved and folder.isExpanded() != saved[path]:
                folder.setExpanded(saved[path])
        self._queue_filter_saved_expansions = None
        self._queue_filter_shown_count = sum(
            1 for t in self.tasks if t.tree_item)

    def _refresh_queue_filter_tick(self):
        """Timer entry point. Cheap while no filter is active, and never a
        tree rebuild: rows only change when the filter's verdict for them
        changed (status change, task added, restored or removed)."""
        if self.queue_filter.is_active():
            self._apply_queue_filter_pass(user_driven=False)
        self.refresh_queue_filter_counts()

    def refresh_queue_filter_counts(self):
        """Keep the status dropdown counts and the 'shown' label in sync."""
        counts = queue_filters.bucket_counts(self.tasks)
        for index, bucket in enumerate(queue_filters.STATUS_FILTERS):
            text = f"{bucket} ({counts[bucket]})"
            if self.queue_status_filter.itemText(index) != text:
                self.queue_status_filter.setItemText(index, text)
        if self.queue_filter.is_active():
            label = self.queue_filter_count_label
            text = f"{self._queue_filter_shown_count} of {len(self.tasks)} shown"
            if label.text() != text:
                label.setText(text)
            if not label.isVisible():
                label.setVisible(True)
        elif self.queue_filter_count_label.isVisible():
            self.queue_filter_count_label.setVisible(False)

    def _queue_row_visible(self, task):
        """Whether a task's row is shown. Hidden rows never receive queue
        actions, so a filter can never silently act on filtered-out work."""
        item = task.tree_item
        if item is None or item.isHidden():
            return False
        parent = item.parent()
        while parent is not None:
            if parent.isHidden():
                return False
            parent = parent.parent()
        return True

    def get_selected_tasks(self):
        # Checkmarks lead, but only among rows the current filter shows: a
        # checked row hidden by the search or status filter is not acted on.
        checked = [t for t in self.tasks
                   if t.tree_item and t.tree_item.checkState(1) == Qt.CheckState.Checked
                   and self._queue_row_visible(t)]
        if checked:
            return checked

        selected_items = self.tree.selectedItems()
        selected_tasks = []
        for item in selected_items:
            if item.isHidden():
                continue
            if item.parent() is None:
                for i in range(item.childCount()):
                    child = item.child(i)
                    if child.isHidden():
                        continue
                    task = next((t for t in self.tasks if t.tree_item == child), None)
                    if task and task not in selected_tasks:
                        selected_tasks.append(task)
            else:
                task = next((t for t in self.tasks if t.tree_item == item), None)
                if task and task not in selected_tasks:
                    selected_tasks.append(task)
        return selected_tasks

    def start_downloads(self):
        for task in self.get_selected_tasks():
            if task.uid in self.workers:
                if task.pause_flag and not task.cancel_flag:
                    task.resume_requested = True
                continue
            if task.status in ("Queued", "Cancelled", "Error", "Paused", "CAPTCHA Timeout"):
                task.status = "Pending"
                task.error_message = ""
                task.cancel_flag = task.pause_flag = False
                self.watch_for_auto_shutdown(task)

    def _pause_task(self, task):
        if task.uid == self._step_extracting:
            return
        task.resume_requested = False
        if (task.uid in self.workers and not task.cancel_flag
                and task.status not in ("Completed", "Error", "CAPTCHA Timeout")):
            task.pause_flag = True
            task.status = "Pausing..."
        elif task.status == "Pending":
            task.status = "Paused"
            task.pause_flag = True

    def pause_selected(self):
        for task in self.get_selected_tasks():
            self._pause_task(task)

    def cancel_selected(self):
        for task in self.get_selected_tasks():
            task.resume_requested = False
            if task.status == "Extracting...":
                task.cancel_flag = True
            elif task.uid in self.workers or task.status in ("Pending", "Paused", "Queued"):
                task.cancel_flag = True
                task.pause_flag = False
                task.status = "Cancelled"

    def retry_selected(self):
        for task in self.get_selected_tasks():
            if (task.uid not in self.workers and self._step_enabled
                    and task.stepwise and task.status.startswith("Extract Error")):
                task.status = "Pending"
                task.cancel_flag = task.pause_flag = False
                task.error_message = ""
                continue
            if task.uid not in self.workers and task.status in ("Error", "CAPTCHA Timeout"):
                task.status = "Pending"
                task.error_message = ""
                task.cancel_flag = False
                task.pause_flag = False
                task.retry_count = 0
                task.retry_at = 0.0
                self.watch_for_auto_shutdown(task)

    def _shared_destination(self, task):
        path = os.path.normcase(os.path.realpath(task.filepath))
        return any(t is not task and t.output_id and
                   os.path.normcase(os.path.realpath(t.filepath)) == path for t in self.tasks)

    def restart_download(self, task):
        """Only after a confirmed removal or a successful repair backup."""
        self.step_runner.restart(task)
        task.stepwise = False
        task.verified_set = None
        task._dl_url = task._dl_cookies = task._dl_user_agent = None
        task.retry_count = 0
        task.retry_at = 0.0
        task.cancel_flag = False
        task.pause_flag = False
        task.output_id = None
        task.segmented = False
        task.progress = 0.0
        task.speed = 0.0
        task.downloaded_bytes = 0
        task.total_bytes = 0
        task.error_message = ""
        task.status = "Pending"
        self.watch_for_auto_shutdown(task)
        # A fresh download of an update asks again when it completes.
        task.install_handled = False
        self.extracted_folders.discard(task.save_dir)

    def _offer_archive_repair(self, tasks, result, before):
        report_verification(self, tasks, result, before, automatic=True)

    def _can_restart_partial(self, task):
        return (task.uid not in self.workers and not task.is_update and not task.verifying_archive
                and task.output_id and task.status in ("Error", "Paused", "Cancelled", "CAPTCHA Timeout"))

    def restart_keep_partial(self):
        """Claim a different destination and leave all previous files alone."""
        for task in self.get_selected_tasks():
            if not self._can_restart_partial(task):
                continue
            try:
                os.makedirs(task.save_dir, exist_ok=True)
                self._keep_partial_and_restart(task)
            except OSError as exc:
                task.status = "Error"
                task.error_message = format_error_message(exc)
                continue
            task._dl_url = task._dl_cookies = task._dl_user_agent = None
            task.retry_count = 0
            task.retry_at = 0.0
            task.cancel_flag = task.pause_flag = False
            task.error_message = ""
            task.status = "Pending"
            self.extracted_folders.discard(task.save_dir)
            self.watch_for_auto_shutdown(task)
        self.trigger_history_save()

    def force_redownload_selected(self):
        tasks_to_redownload = self.get_selected_tasks()
        if not tasks_to_redownload:
            QMessageBox.information(self, "No Selection", "Select one or more tasks to force redownload.")
            return

        active_statuses = {"Downloading", "Pending", "Starting...", "Pausing...", "Extracting..."}

        tasks_to_redownload = [t for t in tasks_to_redownload
                               if t.uid not in self.workers and t.status not in active_statuses]
        if not tasks_to_redownload:
            QMessageBox.information(self, "Busy", "Pause active transfers before restarting.")
            return
        reviewed = {t: removal_plan(t) for t in tasks_to_redownload}
        paths = [path for plan in reviewed.values() for path, _ in plan.targets]
        kept = [path for plan in reviewed.values()
                for path in (plan.path, segment_state_path(plan.path), transfer_meta_path(plan.path))
                if path not in paths and os.path.lexists(path)]
        if paths or kept:
            message = "Restart the selected downloads?"
            if paths:
                message += "\n\nPermanently delete these download files:\n" + "\n".join(paths)
            if kept:
                message += "\n\nKeep these existing files and use a new name if needed:\n" + "\n".join(kept)
            reply = QMessageBox.warning(
                self, "Confirm Force Redownload", message,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if reply != QMessageBox.StandardButton.Yes:
                return

        redownloaded = 0
        skipped = 0
        failed = 0

        live = set(self.tasks)
        for task, plan in reviewed.items():
            if (task not in live or task.uid in self.workers or task.status in active_statuses
                    or self._shared_destination(task) or removal_plan(task) != plan):
                skipped += 1
                continue
            try:
                plan.remove(task)
            except OSError as e:
                failed += 1
                task.status = "Error"
                task.error_message = f"Could not restart download. {format_error_message(e)}"
                continue

            self.restart_download(task)
            redownloaded += 1

        if skipped or failed or redownloaded == 0:
            QMessageBox.information(
                self,
                "Force Redownload",
                f"Queued: {redownloaded}\nSkipped busy or changed tasks: {skipped}\nFailed: {failed}"
            )

    def delete_selected(self):
        tasks_to_delete = self.get_selected_tasks()
        if not tasks_to_delete:
            return
            
        if any(t.uid in self.workers or t.status == "Extracting..." for t in tasks_to_delete):
            QMessageBox.information(self, "Busy", "Pause or cancel active tasks and wait before deleting.")
            return
        delete_files = False
        
        if not self.settings.get("skip_delete_confirmation", False):
            dialog = RemovalDialog(tasks_to_delete, self)
            reviewed = dialog.reviewed
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            dialog.deleteLater()
            if not accepted:
                return
            # Qt can run the scheduler and finish transfers during the modal dialog.
            if (not set(reviewed).issubset(self.tasks) or
                    any(removal_plan(task) != plan for task, plan in reviewed.items())):
                QMessageBox.warning(self, "Queue changed", "Review the selection again. Nothing was removed.")
                return
            delete_files = dialog.disk.isEnabled() and dialog.disk.isChecked()
            if not delete_files and dialog.skip.isChecked():
                self.settings["skip_delete_confirmation"] = True
                save_settings(self.settings)

        if any(t.uid in self.workers or t.status == "Extracting..." or
               (delete_files and self._shared_destination(t)) for t in tasks_to_delete):
            QMessageBox.warning(self, "Busy", "A selected file is in use. No tasks were deleted.")
            return

        failed = 0
        for task in tasks_to_delete:
            if delete_files:
                try:
                    reviewed[task].remove(task)
                except OSError:
                    failed += 1
                    continue
            task.cancel_flag = True
            task.status = "Cancelled"
            if task.tree_item:
                parent = task.tree_item.parent()
                if parent:
                    parent.removeChild(task.tree_item)
                    if parent.childCount() == 0:
                        idx = self.tree.indexOfTopLevelItem(parent)
                        if idx >= 0:
                            self.tree.takeTopLevelItem(idx)
                            
            # 4. Remove from tasks list
            if task in self.tasks:
                self.tasks.remove(task)

        self.apply_queue_filter()
        self.trigger_history_save()
        if failed:
            QMessageBox.warning(self, "Delete", f"Could not safely remove files for {failed} "
                                "download(s). They remain in the queue.")

    def clear_completed(self):
        """Keep filtered-out downloads and pending update installers available."""
        self._clear_queue_entries(
            t for t in self.tasks
            if t.status in ("Completed", "Extracted") and not t.is_update
            and self._queue_row_visible(t) and self.queue_filter.matches(t)
        )

    def clear_finished(self):
        self._clear_queue_entries(
            t for t in self.tasks
            if t.status in ("Completed", "Extracted", "Cancelled", "Extract Cancelled")
        )

    def _clear_queue_entries(self, candidates):
        to_remove = [t for t in candidates if t.uid not in self.workers and not t.verifying_archive]
        if not to_remove:
            return
            
        for t in to_remove:
            if t.tree_item:
                parent = t.tree_item.parent()
                if parent:
                    parent.removeChild(t.tree_item)
                    # If parent batch is now empty, remove it too
                    if parent.childCount() == 0:
                        idx = self.tree.indexOfTopLevelItem(parent)
                        if idx >= 0:
                            self.tree.takeTopLevelItem(idx)
            self.tasks.remove(t)

        self.apply_queue_filter()
        self.trigger_history_save()

    def format_eta(self, seconds):
        if seconds <= 0 or seconds == float('inf'):
            return "-"
        m, s = divmod(int(seconds), 60)
        h, m = divmod(m, 60)
        if h > 0:
            return f"{h}h {m}m"
        elif m > 0:
            return f"{m}m {s}s"
        else:
            return f"{s}s"

    def _open_verification_browser(self):
        request = getattr(self.turnstile_solver, "window_request", None)
        # Never apply a stale click to a different task's challenge.
        if request is not None and request is self._verification_request:
            request.set()
        self.verification_btn.hide()

    def update_ui(self):
        request = getattr(self.turnstile_solver, "window_request", None)
        self._verification_request = request
        self.verification_btn.setVisible(request is not None and not request.is_set())
        if time.monotonic() >= self._badge_refresh_at:
            refresh_badges(self.tasks)
            self._badge_refresh_at = time.monotonic() + 5
        global_speed = 0.0
        
        # Update individual tasks
        for task in self.tasks:
            if not task.tree_item:
                continue
            extracting = task.status == "Extracting..."
            if extracting:
                prog_str = f"{task.extract_progress:.1f}%" if task.extract_progress is not None else "-"
            else:
                prog_str = f"{task.progress:.1f}%" if task.status not in ("Extracted", "Extract Error") else "-"
            speed_str = f"{task.speed:.2f} MB/s" if task.status == "Downloading" else "-"
            size_str = format_size_pair(task.downloaded_bytes, task.total_bytes, self.size_unit)

            eta_str = "-"
            if task.status == "Downloading" and task.speed > 0 and task.total_bytes > 0:
                remaining_bytes = task.total_bytes - task.downloaded_bytes
                eta_seconds = remaining_bytes / (task.speed * 1024 * 1024)
                eta_str = self.format_eta(eta_seconds)
            elif task.status in ("Completed", "Extracted", "Extracting..."):
                eta_str = "-"
            
            if task.tree_item.text(0) != task.filename:
                task.tree_item.setText(0, task.filename)
            label = source_label(task.link)
            if task.tree_item.text(SOURCE_COL) != label:
                task.tree_item.setText(SOURCE_COL, label)
                task.tree_item.setToolTip(SOURCE_COL, f"Source: {label}")
            verified = bool(task.verified_set) and task.status in ("Completed", "Extracted")
            display = task.status + (" ✓" if verified else "")
            if task.status == "Pending" and task.retry_at:
                remaining = math.ceil(task.retry_at - time.monotonic())
                if remaining > 0:
                    display = f"Retry in {self.format_eta(remaining)}"
            checking = task.resume_check_percent
            if checking is not None and task.status == "Downloading":
                display = f"Checking partial {checking}%"
            task.tree_item.setText(2, "Verifying..." if task.verifying_archive else display)
            # Apply word wrap to the tooltip text to avoid very long horizontal lines
            if "Error" in task.status and task.error_message:
                import textwrap
                wrapped_text = "\n".join(textwrap.wrap(task.error_message, width=60))
                task.tree_item.setToolTip(2, wrapped_text)
            elif verified:
                task.tree_item.setToolTip(2, "Archive integrity verified by 7-Zip.")
            elif task.status == "Waiting for you to solve CAPTCHA":
                task.tree_item.setToolTip(
                    2, "Click Open verification browser if needed, then complete the browser check.")
            else:
                task.tree_item.setToolTip(2, "")
            task.tree_item.setText(3, prog_str)
            task.tree_item.setText(4, speed_str)
            task.tree_item.setText(5, eta_str)
            task.tree_item.setText(6, size_str)
            
            if task.status == "Downloading":
                global_speed += task.speed
                
            # Store the progress and status in the item's data for the custom delegate to paint
            # (while extracting, the bar shows extraction progress instead).
            bar_value = (task.extract_progress or 0.0) if extracting else task.progress
            task.tree_item.setData(0, Qt.ItemDataRole.UserRole, bar_value)
            task.tree_item.setData(1, Qt.ItemDataRole.UserRole, task.status)
                
        # Update telemetry stat counters
        active_count = sum(1 for t in self.tasks if t.status in ("Downloading", "Starting...", "Solving CAPTCHA...", "Waiting for you to solve CAPTCHA", "Extracting..."))
        queued_count = sum(1 for t in self.tasks if t.status in ("Queued", "Pending"))
        done_count = sum(1 for t in self.tasks if t.status in ("Completed", "Extracted", "Extract Cancelled"))
        self.stat_active_val.setText(str(active_count))
        self.stat_queued_val.setText(str(queued_count))
        self.stat_done_val.setText(str(done_count))

        self.global_speed_label.setText(f"{global_speed:.2f} MB/s")
        if hasattr(self, 'speed_graph'):
            has_active_dl = any(t.status == "Downloading" for t in self.tasks) or global_speed > 0
            if has_active_dl:
                self.speed_graph.add_sample(global_speed)
            
        # Index the queue once per refresh, including hidden rows in totals.
        by_item = {}
        largest_sizes = {}
        first_added = {}
        for t in self.tasks:
            if t.tree_item is not None:
                by_item[id(t.tree_item)] = t
            largest_sizes[t.save_dir] = max(largest_sizes.get(t.save_dir, 0), t.total_bytes)
            if t.added_at:
                first_added[t.save_dir] = min(first_added.get(t.save_dir, t.added_at), t.added_at)

        for i in range(self.tree.topLevelItemCount()):
            batch_item = self.tree.topLevelItem(i)
            directory = batch_item.data(0, BATCH_PATH_ROLE)
            largest_known = largest_sizes.get(directory, 0)
            total_dl = 0
            total_size = 0
            total_speed = 0.0
            
            all_completed = True
            any_error = False
            any_downloading = False
            extracting_progress = []
            verifying = False
            all_verified = True
            task_sources = set()

            child_count = batch_item.childCount()
            if child_count == 0:
                continue
                
            for j in range(child_count):
                child = batch_item.child(j)
                task = by_item.get(id(child))
                if task:
                    task_sources.add(source_label(task.link))
                    all_verified &= bool(task.verified_set) and task.status in ("Completed", "Extracted")
                    # Add task.total_bytes if it's available
                    if hasattr(task, 'total_bytes') and task.total_bytes > 0:
                        total_dl += getattr(task, 'downloaded_bytes', 0)
                        total_size += task.total_bytes
                    elif task.status == "Downloading" and hasattr(task, 'total_bytes'):
                        total_dl += getattr(task, 'downloaded_bytes', 0)
                        total_size += getattr(task, 'total_bytes', 0)
                    else:
                        # Estimate total size for UI based on largest known file
                        ext = os.path.splitext(task.filename)[1].lower()
                        if ext in ('.rar', '.zip'):
                            total_size += largest_known
                            
                    total_speed += getattr(task, 'speed', 0.0)
                    
                    if task.status not in ("Completed", "Extracted", "Extracting...", "Extract Cancelled"):
                        all_completed = False
                    if task.status == "Extracting...":
                        extracting_progress.append(task.extract_progress)
                        verifying |= task.verifying_archive
                    if "Error" in task.status:
                        any_error = True
                    if task.status in ("Downloading", "Starting...", "Pending"):
                        any_downloading = True
                        
            # Determine batch status
            batch_status = "Queued"
            if all_completed:
                batch_status = "Extracting..." if extracting_progress else "Completed"
            elif any_error:
                batch_status = "Contains Errors"
            elif any_downloading:
                batch_status = "Active"
                
            prog = (total_dl / total_size * 100) if total_size > 0 else 0
            prog_str = f"{prog:.1f}%"
            if batch_status == "Extracting...":
                # The whole folder extracts together, so its tasks share one value.
                known = [p for p in extracting_progress if p is not None]
                prog = sum(known) / len(known) if known else 0.0
                prog_str = f"{prog:.1f}%" if known else "-"
            speed_str = f"{total_speed:.2f} MB/s" if total_speed > 0 else "-"
            size_str = format_size_pair(total_dl, total_size, self.size_unit)
            added_ts = first_added.get(directory, 0)
            batch_item.setText(ADDED_COL, _dt.datetime.fromtimestamp(added_ts).strftime("%Y-%m-%d %H:%M") if added_ts else "-")
            batch_item.setData(ADDED_COL, Qt.ItemDataRole.UserRole, added_ts)

            eta_str = "-"
            if any_downloading and total_speed > 0 and total_size > 0:
                remaining_bytes_batch = total_size - total_dl
                if remaining_bytes_batch > 0:
                    eta_seconds = remaining_bytes_batch / (total_speed * 1024 * 1024)
                    eta_str = self.format_eta(eta_seconds)
            
            label = "Completed ✓" if all_verified and batch_status == "Completed" else batch_status
            batch_item.setText(2, "Verifying..." if verifying else label)
            batch_item.setToolTip(2, "All files passed archive verification." if all_verified else "")
            batch_item.setText(3, prog_str)
            batch_item.setText(4, speed_str)
            batch_item.setText(5, eta_str)
            batch_item.setText(6, size_str)
            if len(task_sources) == 1:
                batch_item.setText(SOURCE_COL, next(iter(task_sources)))
            elif task_sources:
                batch_item.setText(SOURCE_COL, "Multiple")
            else:
                batch_item.setText(SOURCE_COL, "-")
            
            # Store the progress and status in the item's data for the custom delegate to paint
            batch_item.setData(0, Qt.ItemDataRole.UserRole, prog)
            batch_item.setData(1, Qt.ItemDataRole.UserRole, batch_status)

        self._sync_task_notifications()
        # Live filter refresh: status changes and added/restored/removed tasks
        # update what is visible. Visibility only; the tree is not rebuilt.
        self._refresh_queue_filter_tick()
        self.arrange_queue()
        self.check_auto_shutdown()
        self._check_update_task_done()

    def _sync_task_notifications(self):
        """Notify once when a task reaches a completed or failed state."""
        for task in self.tasks:
            if task.uid not in self.workers:
                self._notify_task_if_new(task)

    def _notify_task_if_new(self, task):
        status = task.status
        terminal = (
            status == "Completed"
            or status == "CAPTCHA Timeout"
            or status.startswith("Error")
            or status.startswith("Extract Error")
        )
        if not terminal:
            with self._notification_lock:
                self._notified_task_status.pop(task.uid, None)
            return
        with self._notification_lock:
            if self._notified_task_status.get(task.uid) == status:
                return
            self._notified_task_status[task.uid] = status
            if status == "Completed":
                self.user_stats = user_stats.record_completed(
                    self.user_stats,
                    task.total_bytes or task.downloaded_bytes,
                )
                user_stats.save_stats(self.user_stats, get_stats_path())
        self._notify_download_result(task)

    def handle_auto_shutdown_toggle(self, checked):
        """Arm a fresh shutdown cycle without reacting to completed history."""
        self._auto_shutdown_armed = False
        self._auto_shutdown_triggered = False
        self._auto_shutdown_pending_uids.clear()
        if checked:
            self._show_desktop_notification(
                "Auto Shutdown",
                "The computer will shut down when the queue finishes.",
                False,
            )

    def watch_for_auto_shutdown(self, task):
        """Include explicitly started work even if it finishes between UI ticks."""
        if self.auto_shutdown_checkbox.isChecked():
            self._auto_shutdown_pending_uids.add(task.uid)
            self._auto_shutdown_armed = True

    def check_auto_shutdown(self):
        """Schedule shutdown once an armed queue has completely settled."""
        if (
            self.workers
            or self.step_runner.open_sets()
            or (self._step_enabled and any(
                t.stepwise and t.status == "Completed" and StepRunner.handles(t) for t in self.tasks))
            or getattr(self, "_manual_checks", None)
            or getattr(self, "_reviewing_repair", False)
            or not self.auto_shutdown_checkbox.isChecked()
            or self._auto_shutdown_triggered
        ):
            return

        for task in self.tasks:
            if task.status in AUTO_SHUTDOWN_WORK_STATUSES:
                self._auto_shutdown_pending_uids.add(task.uid)

        if self._auto_shutdown_pending_uids:
            self._auto_shutdown_armed = True

        watched_tasks = [
            task for task in self.tasks
            if task.uid in self._auto_shutdown_pending_uids
        ]
        if not self._auto_shutdown_armed or not watched_tasks:
            return

        # Paused work is intentionally not terminal: resuming it should remain
        # part of the same shutdown cycle.
        if not all(is_auto_shutdown_terminal(task.status) for task in watched_tasks):
            return

        # Extraction runs once per second in the manager. Do not shut down in
        # the brief interval after a batch completes but before extraction
        # starts. A batch with a failed download is not extractable and must
        # not hold shutdown open forever.
        if self.extract_checkbox.isChecked() and not self._step_enabled:
            folders = {}
            for task in self.tasks:
                folders.setdefault(task.save_dir, []).append(task)
            extraction_states = {"Completed", "Extracted", "Extracting..."}
            for folder_name, folder_tasks in folders.items():
                if folder_name in self.extracted_folders:
                    continue
                if any(getattr(task, "is_update", False) for task in folder_tasks):
                    continue
                if (
                    all(task.status in extraction_states for task in folder_tasks)
                    and any(task.status == "Completed" for task in folder_tasks)
                ):
                    return

        self.request_system_shutdown()

    def request_system_shutdown(self):
        self._auto_shutdown_triggered = True
        try:
            kwargs = {"close_fds": True}
            if sys.platform == "win32":
                kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
            subprocess.Popen(auto_shutdown_command(), **kwargs)

            # One-shot: uncheck without resetting the triggered guard while
            # update_ui is still running.
            self.auto_shutdown_checkbox.blockSignals(True)
            self.auto_shutdown_checkbox.setChecked(False)
            self.auto_shutdown_checkbox.blockSignals(False)
            self._show_desktop_notification(
                "Auto Shutdown",
                "Queue finished - system shutdown has been requested.",
                False,
            )
        except Exception as e:
            logging.error("Failed to schedule automatic shutdown: %s", e)
            self._auto_shutdown_triggered = False
            self.auto_shutdown_checkbox.setChecked(False)
            QMessageBox.critical(
                self,
                "Auto Shutdown Failed",
                "The system shutdown could not be scheduled:\n"
                f"{format_error_message(e)}"
            )

    def _toggle_step_mode(self, enabled):
        if enabled:
            warning = (
                "Download one file at a time and permanently delete each ZIP or RAR "
                "after extraction? Existing extracted files can be overwritten.\n\n"
                "Split RARs require unrar. Each consumed part is deleted before the "
                "whole set can be checked. Closing the app or a later extraction "
                "failure can require downloading the entire set again.\n\n"
                "This applies to new downloads this session, including scheduled work.")
            if not find_unrar():
                warning += "\n\nNo unrar found. Split RARs cannot be extracted on this system."
            if QMessageBox.warning(
                    self, "Extract and Delete One by One", warning,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                self.step_checkbox.setChecked(False)
                return
        elif self.step_runner.open_sets() or self._step_extracting:
            QMessageBox.information(self, "Extraction in Progress",
                                    "Finish the current archive before turning this mode off.")
            self.step_checkbox.setChecked(True)
            return
        if not enabled:
            for task in self.tasks:
                task.stepwise = False
        self._step_enabled = enabled
        self.extract_checkbox.setEnabled(not enabled)

    def _run_step_download(self, task):
        self._run_worker(task)
        # Only an explicitly opted-in, successful transfer can authorize
        # extraction. Paused, failed and restored rows carry no such grant.
        task.stepwise = task.status == "Completed" and not task.is_update

    def _dispatch_step(self):
        if self.workers or self._manual_checks or any(t.verifying_archive for t in self.tasks):
            return
        self.step_runner.drop_missing(self.tasks)
        action = self.step_runner.next_action(self.tasks)
        if not action:
            return
        kind, task = action
        if kind == "extract":
            if self._shared_destination(task):
                task.status = "Extract Error"
                task.error_message = "Multiple tasks share this file. Archive kept."
                return
            self._notify_task_if_new(task)
            task.cancel_flag = False
            task.extract_progress = None
            task.status = "Extracting..."
            self._step_extracting = task.uid
            target = self.step_runner.extract
        else:
            task.stepwise = False
            task.error_message = ""
            task.status = "Starting..."
            target = self._run_step_download
        thread = threading.Thread(target=target, args=(task,), daemon=True)
        self.workers[task.uid] = (task, thread)
        try:
            thread.start()
        except RuntimeError:
            self.workers.pop(task.uid)
            self._step_extracting = None
            task.status = "Error"
            task.error_message = "Could not start the worker."

    def download_manager(self):
        """GUI-thread dispatch. Only release a slot after the worker exits."""
        for uid, (task, thread) in list(self.workers.items()):
            if thread.is_alive():
                continue
            del self.workers[uid]
            if uid == self._step_extracting:
                self._step_extracting = None
                self.trigger_history_save()
                continue
            if task.cancel_flag:
                task.status = "Cancelled"
            elif task.pause_flag and task.status != "Completed":
                task.status = "Pending" if task.resume_requested else "Paused"
                task.pause_flag = not task.resume_requested
            task.resume_requested = False
            self.trigger_history_save()

        if self._step_enabled:
            self._dispatch_step()
            return

        for task in self.tasks:
            if len(self.workers) >= self.max_workers:
                break
            if (task.status != "Pending" or task.uid in self.workers
                    or task.retry_at > time.monotonic()):
                continue
            task.stepwise = False
            task.status = "Starting..."
            thread = threading.Thread(target=self._run_worker, args=(task,), daemon=True)
            self.workers[task.uid] = (task, thread)
            thread.start()
        if self.extract_checkbox.isChecked():
            self.check_extraction()

    def _run_worker(self, task):
        try:
            if not self._stopped(task):
                self.download_worker(task)
        except Exception as exc:
            task.status = "Error"
            task.error_message = format_error_message(exc)
            logging.error("Transfer failed for task %s (%s)",
                          task.uid, type(exc).__name__)

    def _stopped(self, task):
        targets = self.offpeak_session_uids
        if targets is not None and task.uid in targets and not offpeak.is_within_window(
                _dt.datetime.now(), self.schedule):
            task.pause_flag = True
        return task.pause_flag or task.cancel_flag

    def _stop_replacement(self, task, original_size, stored_total, original_progress):
        """Restore progress for the untouched partial when discarding a staged body."""
        if not self._stopped(task):
            return False
        task.downloaded_bytes = original_size
        task.total_bytes = stored_total or task.total_bytes
        task.progress = original_progress
        task.status = "Cancelled" if task.cancel_flag else "Paused"
        task.speed = 0
        return True

    def _reserve(self, task):
        reserve_destination(task)
        self.trigger_history_save()

    def _keep_partial_and_restart(self, task):
        # Keep rejected bytes untouched. A new exclusive destination also
        # prevents treating a sparse partial as a contiguous prefix.
        reserve_destination(task, fresh=True)
        task.verified_set = None
        self.trigger_history_save()

    def manual_extract_selected(self):
        if self._step_enabled:
            QMessageBox.information(self, "Extraction", "Turn off one-by-one mode for manual extraction.")
            return
        selected_tasks = self.get_selected_tasks()
        if not selected_tasks:
            QMessageBox.information(self, "No Selection", "Select one or more tasks to extract.")
            return
            
        # Group tasks by destination to extract batch-by-batch
        folders = {}
        for task in selected_tasks:
            if task.save_dir not in folders:
                folders[task.save_dir] = []
            folders[task.save_dir].append(task)
            
        to_extract = {}
        for directory in folders:
            batch = [t for t in self.tasks if t.save_dir == directory]
            if any(t.uid in self.workers or t.is_update or
                   (t.status != "Completed" and not t.status.startswith("Extract")) or
                   t.status == "Extracting..." for t in batch):
                QMessageBox.information(self, "Extraction", f"Finish all downloads in {directory} first.")
                continue
            to_extract[directory] = batch

        # Multipart archives require the whole batch, including filtered rows.
        hidden = {directory: sum(not self._queue_row_visible(t) for t in batch)
                  for directory, batch in to_extract.items()}
        if any(hidden.values()):
            batches = "\n".join(f"  • {name} ({count} hidden)"
                                for name, count in hidden.items() if count)
            reply = QMessageBox.question(
                self, "Extract hidden files?",
                f"Extract Now processes entire batches, including {sum(hidden.values())} "
                f"hidden file(s):\n\n{batches}\n\n"
                "This can overwrite existing files. Extract these batches?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if reply != QMessageBox.StandardButton.Yes:
                return

        # Re-extracting overwrites what's on disk, so confirm it first.
        already = [name for name, folder_tasks in to_extract.items() if self._already_extracted(folder_tasks)]
        if already:
            shown = "\n".join(f"  • {name}" for name in already[:10])
            if len(already) > 10:
                shown += f"\n  … and {len(already) - 10} more"
            reply = QMessageBox.question(
                self, "Already Extracted",
                f"These are already extracted:\n\n{shown}\n\n"
                "Extract them again? Existing files will be overwritten.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if reply != QMessageBox.StandardButton.Yes:
                for name in already:
                    to_extract.pop(name)

        for directory, all_folder_tasks in to_extract.items():
            # Modal confirmations can let another extraction start or the batch change.
            if ([t for t in self.tasks if t.save_dir == directory] != all_folder_tasks
                    or any(t.uid in self.workers or t.status == "Extracting..." or
                           (t.status != "Completed" and not t.status.startswith("Extract"))
                           for t in all_folder_tasks)):
                continue
            self._start_extraction(all_folder_tasks, force=True)

    def _start_extraction(self, tasks, force=False):
        # Reserve the batch on the GUI thread before the worker is scheduled.
        directory = tasks[0].save_dir
        previous = [(t.status, t.cancel_flag) for t in tasks]
        self.extracted_folders.add(directory)
        for task in tasks:
            task.status = "Extracting..."
            task.cancel_flag = False
        try:
            args = (tasks, True) if force else (tasks,)
            threading.Thread(target=self.extract_folder, args=args, daemon=True).start()
        except Exception:
            for task, (status, cancelled) in zip(tasks, previous):
                task.status, task.cancel_flag = status, cancelled
            self.extracted_folders.discard(directory)
            raise

    def check_extraction(self):
        # Group tasks by folder
        folders = {}
        for task in self.tasks:
            if task.save_dir not in folders:
                folders[task.save_dir] = []
            folders[task.save_dir].append(task)
            
        for directory, tasks_in_folder in folders.items():
            if directory in self._manual_checks:
                continue
            if directory in self.extracted_folders or any(t.uid in self.workers for t in tasks_in_folder):
                continue

            # Never auto-extract an app-update download.
            if any(getattr(t, "is_update", False) for t in tasks_in_folder):
                continue

            valid_extraction_statuses = {"Completed", "Extracted", "Extracting..."}
            if tasks_in_folder and all(t.status in valid_extraction_statuses for t in tasks_in_folder):
                if all(t.status == "Extracted" for t in tasks_in_folder):
                    self.extracted_folders.add(directory)
                    continue
                    
                # If ANY task in this folder is currently Extracting..., don't spawn another thread
                if any(t.status == "Extracting..." for t in tasks_in_folder):
                    continue

                # Make sure a just-finished batch notifies before its status
                # moves on to Extracting... (the UI timer may not have ticked).
                for task in tasks_in_folder:
                    self._notify_task_if_new(task)

                self.extracted_folders.add(directory)
                if not self._archive_volumes(tasks_in_folder):
                    continue
                self._start_extraction(tasks_in_folder)

    @staticmethod
    def _archive_volumes(tasks):
        """First volume of each archive in save_dir, i.e. what the extractor is given."""
        save_dir = tasks[0].save_dir
        files = sorted(t.filename for t in tasks if t.save_dir == save_dir and os.path.isfile(t.filepath))
        vols = []
        for f in files:
            # 1. Main multipart start (.part01.rar, .part1.rar)
            if re.search(r'\.part0*1\.rar$', f, re.IGNORECASE):
                vols.append(os.path.join(save_dir, f))
            # 2. Sequential start (.001)
            elif re.search(r'\.001$', f):
                vols.append(os.path.join(save_dir, f))
            # 3. Standalone archives (not part of a sequence)
            elif f.lower().endswith(('.rar', '.zip', '.7z', '.tar', '.gz', '.xz', '.bz2', '.tgz')) and not re.search(r'\.part\d+\.rar$', f, re.IGNORECASE):
                vols.append(os.path.join(save_dir, f))
        return vols

    @staticmethod
    def _find_extractor():
        """(extractor_type, command, seven_zip) for this platform; extractor_type
        is None if nothing is installed. seven_zip reads archive listings, also
        when WinRAR does the extracting, and is None if no 7-Zip is available."""
        extractor_type = None
        base_cmd = None
        bundled_7z = None
        if sys.platform == 'win32':
            # Windows: prefer installed 7-Zip > WinRAR > bundled 7z.exe
            if hasattr(sys, '_MEIPASS'):
                bundled_7z = os.path.join(sys._MEIPASS, '7z.exe')
            else:
                bundled_7z = os.path.join(os.path.dirname(os.path.abspath(__file__)), '7z.exe')
            roots = [os.environ.get(key) for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")]
            roots.extend((r"C:\Program Files", r"C:\Program Files (x86)"))

            def installed(app, exe):
                return next((os.path.join(root, app, exe) for root in roots
                             if root and os.path.isabs(root) and os.path.isfile(os.path.join(root, app, exe))), None)

            installed_7z = installed("7-Zip", "7z.exe")
            installed_winrar = installed("WinRAR", "WinRAR.exe")
            if installed_7z:
                extractor_type = '7z'
                base_cmd = installed_7z
            elif installed_winrar:
                extractor_type = 'winrar'
                base_cmd = installed_winrar
            elif os.path.exists(bundled_7z):
                extractor_type = '7z'
                base_cmd = bundled_7z
        else:
            # 7z (p7zip, or Ubuntu's 7zip package); Debian 12's 7zip only has 7zz.
            # Prefer a 7-Zip shipped with the app (the Linux bundle/AppImage/
            # Flatpak include one) so extraction works without a system 7z.
            search_dirs = []
            if hasattr(sys, '_MEIPASS'):
                search_dirs.append(sys._MEIPASS)
            search_dirs.append(os.path.dirname(os.path.abspath(sys.executable)))
            search_dirs.append(os.path.dirname(os.path.abspath(__file__)))
            bundled_7z = next(
                (p for d in search_dirs
                 for p in (os.path.join(d, n) for n in ('7zz', '7z', '7za'))
                 if os.path.isfile(p) and os.access(p, os.X_OK)),
                None,
            )
            seven_zip_cmd = bundled_7z or next(
                (n for n in ('7z', '7zz', '7za') if shutil.which(n)), None)
            if seven_zip_cmd:
                extractor_type = '7z'
                base_cmd = seven_zip_cmd
            elif shutil.which('unrar'):
                extractor_type = 'unrar'
                base_cmd = 'unrar'

        if extractor_type == '7z':
            seven_zip = base_cmd
        elif bundled_7z and os.path.exists(bundled_7z):
            seven_zip = bundled_7z
        else:
            seven_zip = next((shutil.which(n) for n in ('7z', '7zz', '7za') if shutil.which(n)), None)
        return extractor_type, base_cmd, seven_zip

    def _already_extracted(self, tasks_in_folder):
        """True if the folder is marked Extracted, or every file in its
        archives is already on disk with the right size."""
        if all(t.status == "Extracted" for t in tasks_in_folder):
            return True
        save_dir = tasks_in_folder[0].save_dir
        try:
            vols = self._archive_volumes(tasks_in_folder)
        except OSError:
            return False
        seven_zip = self._find_extractor()[2]
        if not vols or not seven_zip:
            return False
        for vol in vols:
            entries = list_archive(seven_zip, vol)
            if not (entries and is_extracted(entries, save_dir)):
                return False
        return True

    def _verify_before_extraction(self, tasks, volumes, seven_zip, should_stop):
        """Only verify sets that Auto-Extract will actually open."""
        starts = set(volumes)
        names = analyze_filenames(QueuedFile(t.save_dir, t.filename) for t in tasks)
        members = set()
        for group in names.sets:
            paths = {os.path.join(group.folder, v.filename) for v in group.volumes}
            if starts.intersection(paths):
                members.update(paths)
        inputs = [VolumeInput(t.filepath, t.total_bytes or None)
                  for t in tasks if t.filepath in members]

        def progress(value):
            for task in tasks:
                task.extract_progress = value

        checked = [t for t in tasks if t.filepath in members]
        before = snapshot(checked)
        for task in tasks:
            task.verifying_archive = True
        try:
            result = verify_archive_files(
                inputs, shutil.which(seven_zip) if seven_zip else None,
                on_progress=progress, should_stop=should_stop)
        finally:
            for task in tasks:
                task.verifying_archive = False
                task.extract_progress = None
        if result.cancelled or should_stop():
            raise ExtractionCancelled()
        failures = [f"{group.entry_volume or group.base} — {group.message}"
                    for group in result.sets if group.outcome is not Outcome.VERIFIED]
        stable = record_verification(checked, result, before)
        if not stable:
            failures.append("Files changed during verification. Check them again.")
        if not starts.issubset(members):
            failures.append("An archive could not be checked by 7-Zip.")
        if not failures:
            return True
        message = "Auto-Extract stopped before writing files. " + " ".join(failures[:3])
        for task in tasks:
            task.status = "Extract Error (Verification)"
            task.error_message = message
        self.extracted_folders.discard(tasks[0].save_dir)
        self.trigger_history_save()
        if stable and any(group.damaged_volumes for group in result.sets):
            self._repair_requested.emit(checked, result, before)
        return False

    def extract_folder(self, tasks_in_folder, force=False):
        save_dir = tasks_in_folder[0].save_dir

        for t in tasks_in_folder:
            t.status = "Extracting..."
            t.extract_progress = None

        # Cancel (or Delete) on any task of the folder stops its extraction.
        def should_stop():
            return any(t.cancel_flag for t in tasks_in_folder)

        try:
            vols_to_extract = self._archive_volumes(tasks_in_folder)
            if not vols_to_extract:
                for t in tasks_in_folder:
                    t.status = "Extract Error (No File)"
                    t.error_message = f"No archive file was found in {save_dir}."
                self.extracted_folders.discard(save_dir)
                return

            extractor_type, base_cmd, seven_zip = self._find_extractor()
            if not extractor_type:
                for t in tasks_in_folder:
                    t.status = "Extract Error (No extractor found)"
                    t.error_message = "No supported extractor was found. Install 7-Zip or WinRAR, then retry extraction."
                self.extracted_folders.discard(save_dir)
                return

            if not force and self.settings.get("verify_before_extract", False):
                if not self._verify_before_extraction(
                        tasks_in_folder, vols_to_extract, seven_zip, should_stop):
                    return

            listings = [list_archive(seven_zip, vol) if seven_zip else None for vol in vols_to_extract]

            # Auto-extract skips archives whose files are already all on disk
            # with matching sizes (e.g. extracted earlier, outside the app or
            # before the history was reset).
            if not force and all(entries and is_extracted(entries, save_dir) for entries in listings):
                for t in tasks_in_folder:
                    t.status = "Extracted"
                    t.error_message = ""
                    t.extract_progress = None
                self.trigger_history_save()
                return

            # Weight each archive by its unpacked size so the bar moves evenly
            # across a folder with several archives.
            weights = [sum(size for _, size in entries) if entries else 0 for entries in listings]
            if not all(weights):
                weights = [1] * len(vols_to_extract)
            total_weight = sum(weights)
            done_weight = 0

            # Extract each base volume found
            for vol, weight in zip(vols_to_extract, weights):
                if should_stop():
                    raise ExtractionCancelled()
                if extractor_type == '7z':
                    cmd = [base_cmd, 'x', vol, f'-o{save_dir}', '-y', '-bsp1', '-bso0']
                elif extractor_type == 'winrar':
                    cmd = [base_cmd, 'x', '-y', vol, f'{save_dir}\\']
                elif extractor_type == 'unrar':
                    cmd = [base_cmd, 'x', vol, f'{save_dir}/', '-y']

                def report(percent, base=done_weight, weight=weight):
                    value = (base + weight * percent / 100) / total_weight * 100
                    for t in tasks_in_folder:
                        t.extract_progress = value

                returncode, output = run_with_progress(cmd, report, should_stop)
                if returncode != 0:
                    raise subprocess.CalledProcessError(returncode, cmd, output=output)
                done_weight += weight

            for t in tasks_in_folder:
                t.status = "Extracted"
                t.error_message = ""
                t.extract_progress = None
            self.trigger_history_save()

        except ExtractionCancelled:
            # Partly extracted files stay on disk; "Extract Now" redoes it. The
            # folder stays in extracted_folders and the status isn't one
            # check_extraction picks up, so auto-extract won't restart it.
            for t in tasks_in_folder:
                if t.status == "Extracting...":  # a deleted task is already "Cancelled"
                    t.status = "Extract Cancelled"
                t.extract_progress = None
                t.cancel_flag = False
            self.trigger_history_save()
        except subprocess.CalledProcessError as e:
            logging.error(f"Extraction error (subprocess): {e}\n{(e.output or '')[-500:]}", exc_info=True)
            for t in tasks_in_folder:
                t.status = "Extract Error (Corrupt?)"
                t.error_message = f"Extractor failed with exit code {e.returncode}. The archive may be corrupt, incomplete, or password-protected."
            self.extracted_folders.discard(save_dir)
            self.trigger_history_save()
        except Exception as e:
            logging.error(f"Extraction error: {e}", exc_info=True)
            for t in tasks_in_folder:
                t.status = f"Extract Error"
                t.error_message = f"Extraction failed: {format_error_message(e)}"
            self.extracted_folders.discard(save_dir)
            self.trigger_history_save()

    def _check_host_resume(self, task, url, headers, current, total, ranges,
                           final_url, *, cookies=None):
        """Recheck every saved byte before trusting a refreshed host URL.

        An ETag is scoped to its resource. The same ETag and length alone
        cannot authorize combining bytes from different download targets.
        """
        if (not current or not current.verified or not current.etag or not total
                or not current.target_id or current.target_id == target_id(final_url)
                or task.is_update or task._dl_url != url or url == task.link
                or current.source_id != source_id(task.link)
                or default_registry().lookup(task.link).resolution_kind is ResolutionKind.DIRECT):
            return current

        try:
            return self._verify_saved_ranges(task, url, headers, current, total, ranges,
                                             final_url, cookies)
        finally:
            task.resume_check_percent = None

    def _verify_saved_ranges(self, task, url, headers, current, total, ranges, final_url, cookies):
        checked = 0
        saved_size = sum(stop - start for start, stop in ranges)
        task.resume_check_percent = 0

        def mismatch():
            raise RemoteFileChanged(
                "Could not verify saved bytes against the refreshed link. Your partial file was kept.")

        stamp = file_stamp(task.filepath)
        require_destination(task.filepath, task.output_id, stamp)
        refreshed = None
        with open(task.filepath, "rb") as saved:
            info = os.fstat(saved.fileno())
            if (info.st_dev, info.st_ino) != stamp[:2]:
                raise DestinationChanged("The download destination changed.")
            for start, stop in ranges:
                if start == stop:
                    continue
                if self._stopped(task):
                    return current
                request_headers = {**headers, "Range": f"bytes={start}-{stop - 1}",
                                   "If-Range": current.etag, "Accept-Encoding": "identity"}
                if cookies is None:
                    req = urllib.request.Request(url, headers=request_headers)
                    response = urllib.request.urlopen(req, timeout=30)
                else:
                    response = self._session_request(
                        "GET", url, headers=request_headers, cookies=cookies, stream=True, timeout=30)
                with contextlib.closing(response) as r:
                    status = r.status if cookies is None else r.status_code
                    if (status != 206 or encoded_body(r.headers)
                            or parse_content_range(get_header(r.headers, "Content-Range") or "")
                            != (start, stop - 1, total)):
                        mismatch()
                    refreshed = bind_or_verify(
                        refreshed, status=status, headers=r.headers,
                        source_url=task.link, final_url=response_final_url(r, url))
                    if (refreshed.etag != current.etag or not refreshed.target_id
                            or refreshed.target_id != target_id(final_url)):
                        mismatch()
                    saved.seek(start)
                    left = stop - start
                    chunks = (iter(lambda: r.read(65536), b"") if cookies is None
                              else r.iter_content(chunk_size=65536))
                    for chunk in chunks:
                        if self._stopped(task):
                            return current
                        self.limiter.consume(len(chunk))
                        if len(chunk) > left or saved.read(len(chunk)) != chunk:
                            mismatch()
                        left -= len(chunk)
                        checked += len(chunk)
                        task.resume_check_percent = checked * 100 // saved_size
                    if left:
                        mismatch()
        require_destination(task.filepath, task.output_id, stamp)
        return refreshed or current

    def _download_direct_file(self, task, url=None):
        """Download a plain, direct URL via urllib (stdlib), with resume,
        pause/cancel and progress. Used for app updates and providers whose
        resolved transfer mode is DIRECT (ordinary files, FileKeeper, BZZHR).
        Kept off the shared curl_cffi session, which hangs (curl 28) for a
        manager-spawned worker that skips the browser-resolution path."""
        try:
            os.makedirs(task.save_dir, exist_ok=True)
        except Exception as e:
            task.status = "Error"
            task.error_message = (
                f"Failed to create download folder '{task.save_dir}'. "
                f"{format_error_message(e)}")
            self.trigger_history_save()
            return

        url = url or task.link
        headers = {"User-Agent": f"PlatinumSpoon/{APP_VERSION}"}
        if self._stopped(task):
            return
        try:
            self._adopt_server_filename(task, url, headers)
        except urllib.error.HTTPError as exc:
            self._update_download_failed(task, exc)
            return
        if self._stopped(task):
            return
        self._reserve(task)
        if self._download_segmented(task, url, headers):
            return

        initial_size = os.path.getsize(task.filepath) if os.path.exists(task.filepath) else 0
        original_stamp = file_stamp(task.filepath)
        original_size = initial_size
        original_progress = task.progress
        old_output_id = task.output_id
        task.status = "Downloading"
        task.error_message = ""
        stored_validator = None
        stored_total = 0
        replacing = False
        committed = False
        try:
            stored_validator, stored_total = load_transfer_meta(task.filepath, task.output_id)
            if stored_total and initial_size > stored_total:
                raise RemoteFileChanged(
                    f"The partial file ({initial_size} bytes) exceeds the recorded download size "
                    f"({stored_total} bytes). Your partial file was kept."
                )
            legacy_partial = bool(initial_size > 0 and stored_validator is None)
            sent_if_range = False
            if (initial_size and stored_total and stored_validator and stored_validator.verified
                    and task._dl_url == url and url != task.link
                    and stored_validator.target_id != target_id(url)):
                try:
                    probe = probe_metadata(url, headers)
                except OSError as exc:
                    if isinstance(exc, urllib.error.HTTPError):
                        if refused_form_transfer(task, exc):
                            raise
                        exc.close()
                    probe = None  # A rejected probe must not block a normal ranged GET.
                if (probe and probe.accepts_ranges and probe.total == stored_total
                        and probe.etag == stored_validator.etag):
                    stored_validator = self._check_host_resume(
                        task, url, headers, stored_validator, stored_total,
                        [(0, initial_size)], probe.final_url)
                if self._stopped(task):
                    return
            req = urllib.request.Request(url, headers=headers)
            if initial_size > 0:
                req.add_header("Range", f"bytes={initial_size}-")
                ir = if_range_value(stored_validator)
                if ir is not None:
                    req.add_header("If-Range", ir)
                    sent_if_range = True
            try:
                response = urllib.request.urlopen(req, timeout=30)
            except urllib.error.HTTPError as rejected:
                if (rejected.code != 416 or not initial_size or
                        rejected.headers.get("Content-Range")):
                    raise
                rejected.close()
                if self._stopped(task):
                    return
                self._keep_partial_and_restart(task)
                initial_size = 0
                original_stamp = file_stamp(task.filepath)
                original_size = 0
                original_progress = 0.0
                old_output_id = task.output_id
                stored_validator = None
                stored_total = 0
                legacy_partial = False
                sent_if_range = False
                response = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30)
            with contextlib.closing(response) as r:
                status = getattr(r, "status", 200) or 200
                final_url = response_final_url(r, url)
                active_validator = bind_or_verify(
                    stored_validator,
                    allow_staged_full_body=bool(stored_total),
                    status=status,
                    headers=r.headers,
                    final_url=final_url,
                    source_url=task.link,
                    sent_if_range=sent_if_range,
                    has_local_bytes=bool(initial_size > 0),
                    legacy_partial=legacy_partial,
                )
                write_offset, task.total_bytes = response_plan(
                    status, r.headers, original_size,
                    expected_total=stored_total,
                    allow_wildcard=active_validator.verified,
                )
                if stored_total and not task.total_bytes:
                    task.total_bytes = stored_total
                replacing = bool(original_size > 0 and write_offset == 0)
                if self._stopped(task):
                    return
                if replacing:
                    task.downloaded_bytes = 0
                    now = time.time()
                    samples = deque([(now, 0)])
                    with staged_replacement(task.filepath, old_output_id, original_stamp) as (f, commit):
                        while True:
                            if self._stop_replacement(task, original_size, stored_total, original_progress):
                                return
                            chunk = r.read(65536)
                            if not chunk:
                                break
                            self.limiter.consume(len(chunk))
                            task.downloaded_bytes = write_staged_chunk(
                                f, chunk, task.downloaded_bytes, task.total_bytes
                            )
                            now = time.time()
                            samples.append((now, task.downloaded_bytes))
                            while len(samples) > 1 and now - samples[0][0] > 3:
                                samples.popleft()
                            w0t, w0b = samples[0]
                            dur = now - w0t
                            if dur > 0:
                                task.speed = ((task.downloaded_bytes - w0b) / dur) / (1024 * 1024)
                            if task.total_bytes > 0:
                                task.progress = min(
                                    100.0, (task.downloaded_bytes / task.total_bytes) * 100)
                        raw_cl = get_header(r.headers, "Content-Length")
                        has_cl = raw_cl is not None and str(raw_cl).strip() != ""
                        mismatch_cls = RemoteFileChanged if not has_cl else IOError
                        result = commit(
                            task.total_bytes, min_size=original_size, size_mismatch_cls=mismatch_cls,
                            should_stop=lambda: self._stop_replacement(
                                task, original_size, stored_total, original_progress),
                        )
                        if result is None:
                            return
                        size, new_output_id = result
                        committed = True
                        replacing = False
                        task.output_id = new_output_id
                        task.downloaded_bytes = size
                        task.total_bytes = size
                        task.progress = 100
                        task.speed = 0
                    self.trigger_history_save()
                    remove_owned_meta(task.filepath, old_output_id)
                else:
                    # Persist validator synchronously before opening the output file.
                    save_transfer_meta(
                        task.filepath, task.output_id, active_validator,
                        total=task.total_bytes or stored_total,
                    )
                    task.downloaded_bytes = write_offset

                    now = time.time()
                    samples = deque([(now, task.downloaded_bytes)])
                    with open_destination(task.filepath, task.output_id, original_stamp, write_offset) as f:
                        while True:
                            if self._stopped(task) and task.pause_flag:
                                task.status = "Paused"; task.speed = 0; return
                            if task.cancel_flag:
                                task.status = "Cancelled"; task.speed = 0; return
                            chunk = r.read(65536)
                            if not chunk:
                                break
                            self.limiter.consume(len(chunk))
                            f.write(chunk)
                            task.downloaded_bytes += len(chunk)
                            now = time.time()
                            samples.append((now, task.downloaded_bytes))
                            while len(samples) > 1 and now - samples[0][0] > 3:
                                samples.popleft()
                            w0t, w0b = samples[0]
                            dur = now - w0t
                            if dur > 0:
                                task.speed = ((task.downloaded_bytes - w0b) / dur) / (1024 * 1024)
                            if task.total_bytes > 0:
                                task.progress = min(
                                    100.0, (task.downloaded_bytes / task.total_bytes) * 100)

                    task.downloaded_bytes = check_size(task.filepath, task.total_bytes)
                    remove_owned_meta(task.filepath, task.output_id)
            task.progress = 100
            task.speed = 0
            task.status = "Completed"
            task.error_message = ""
            self.trigger_history_save()
        except urllib.error.HTTPError as he:
            if replacing:
                task.downloaded_bytes = original_size
                task.total_bytes = stored_total or task.total_bytes
                task.progress = original_progress
            if he.code == 416 and initial_size > 0:
                server_total = content_range_total(he.headers.get("Content-Range"))
                if stored_total and server_total and server_total != stored_total:
                    self._update_download_failed(
                        task, RemoteFileChanged(
                            f"Remote file size changed from {stored_total} to {server_total} bytes. "
                            "Your partial file was kept."
                        )
                    )
                    return
                if server_total and initial_size == server_total:
                    if stored_validator is not None:
                        try:
                            raw_etag = get_header(he.headers, "ETag")
                            if stored_validator.etag is not None and raw_etag is None:
                                probe_req = urllib.request.Request(
                                    url, headers={**headers, "Range": "bytes=0-0", "If-Range": if_range_value(stored_validator)}
                                )
                                with contextlib.closing(urllib.request.urlopen(probe_req, timeout=30)) as pr:
                                    pr_status = getattr(pr, "status", 200) or 200
                                    if pr_status not in (200, 206):
                                        raise RemoteFileChanged(
                                            f"Could not verify completed download (HTTP {pr_status}). Your file was kept."
                                        )
                                    if pr_status == 206:
                                        cr = parse_content_range(get_header(pr.headers, "Content-Range"))
                                        if not cr or cr[2] != initial_size:
                                            raise RemoteFileChanged(
                                                "Remote file size changed before completion could be verified. Your file was kept."
                                            )
                                    elif pr_status == 200:
                                        cl = get_header(pr.headers, "Content-Length")
                                        if cl is not None:
                                            try:
                                                parsed_cl = int(str(cl).strip())
                                            except ValueError as exc:
                                                raise RemoteFileChanged(
                                                    "Could not verify completed download size. Your file was kept."
                                                ) from exc
                                            if parsed_cl != initial_size:
                                                raise RemoteFileChanged(
                                                    "Remote file size changed before completion could be verified. Your file was kept."
                                                )
                                    bind_or_verify(
                                        stored_validator,
                                        status=pr_status,
                                        headers=pr.headers,
                                        final_url=response_final_url(pr, url),
                                        source_url=task.link,
                                        sent_if_range=True,
                                        has_local_bytes=True,
                                        legacy_partial=legacy_partial,
                                    )
                            else:
                                bind_or_verify(
                                    stored_validator,
                                    status=416,
                                    headers=he.headers,
                                    final_url=response_final_url(he, url),
                                    source_url=task.link,
                                    sent_if_range=sent_if_range,
                                    has_local_bytes=True,
                                    legacy_partial=legacy_partial,
                                )
                        except Exception as vexc:
                            self._update_download_failed(task, vexc)
                            return
                    try:
                        require_destination(task.filepath, task.output_id, original_stamp)
                    except DestinationChanged as exc:
                        self._update_download_failed(task, exc)
                        return
                    remove_owned_meta(task.filepath, task.output_id)
                    task.total_bytes = initial_size
                    task.downloaded_bytes = initial_size
                    task.progress = 100
                    task.speed = 0
                    task.status = "Completed"
                    task.error_message = ""
                    self.trigger_history_save()
                    return
                if server_total and initial_size > server_total:
                    self._update_download_failed(
                        task, RemoteFileChanged(
                            f"The partial file was {initial_size} bytes but the server file "
                            f"is {server_total} bytes. File kept. Review it before using Force Redownload."))
                else:
                    self._update_download_failed(
                        task, IOError(f"Server rejected the resume range (HTTP 416); "
                                      f"local size {initial_size} bytes."))
                return
            hint = direct_error_hint(task.link, he.code)
            if hint:
                task.status, task.error_message = "Error", hint
                self.trigger_history_save()
                return
            self._update_download_failed(task, he)
        except Exception as e:
            if replacing:
                task.downloaded_bytes = original_size
                task.total_bytes = stored_total or task.total_bytes
                task.progress = original_progress
            self._update_download_failed(task, e, allow_retry=not committed)

    def _adopt_server_filename(self, task, url, headers):
        """Links without an extension carry no file name, so the task would
        be named after the id with no extension. Before anything is written,
        take the name the server sends (Content-Disposition) instead."""
        if not needs_server_filename(task):
            return
        try:
            req = urllib.request.Request(url, headers={**headers, "Range": "bytes=0-0"})
            with contextlib.closing(urllib.request.urlopen(req, timeout=30)) as r:
                name = filename_from_content_disposition(r.headers.get("Content-Disposition"))
        except Exception as e:
            if refused_form_transfer(task, e):
                raise
            if isinstance(e, urllib.error.HTTPError):
                e.close()
            logging.warning("Could not read the server file name for task %s (%s)",
                            task.uid, type(e).__name__)
            return
        if name and name != task.filename:
            task.filename = name
            task.filepath = os.path.normpath(os.path.join(task.save_dir, name))
            self.trigger_history_save()

    def _download_segmented(self, task, url, headers):
        """Download over several connections when the server supports ranges.
        Returns True when it handled the task (finished, paused, cancelled or
        failed) and False to fall back to the single-connection path."""
        connections = max(1, int(self.settings.get("max_connections", 4)))
        state = segment_state_path(task.filepath)
        resuming = os.path.exists(state)
        if connections <= 1 and not resuming:
            return False
        probe_meta = None
        try:
            if probe_ranges is _default_probe_ranges:
                probe_meta = probe_metadata(url, headers)
                total, ranges = probe_meta.total, probe_meta.accepts_ranges
            else:
                total, ranges = probe_ranges(url, headers)
        except Exception as e:
            if (resuming and isinstance(e, urllib.error.HTTPError) and
                    e.code == 416 and not e.headers.get("Content-Range")):
                e.close()
                if self._stopped(task):
                    return True
                self._keep_partial_and_restart(task)
                return False
            if not resuming and not refused_form_transfer(task, e):
                if isinstance(e, urllib.error.HTTPError):
                    e.close()
                return False  # let the single-connection path report it
            self._update_download_failed(task, e)
            return True
        if not ranges or total <= 0:
            if resuming:
                self._update_download_failed(task, IOError(
                    "Server no longer supports ranges. Use Force Redownload to restart."))
                return True
            return False
        if total < 2 * MIN_SEGMENT and not resuming:
            return False  # too small to be worth splitting

        task.status = "Downloading"
        task.error_message = ""
        task.total_bytes = total
        samples = deque()

        def on_progress(done):
            now = time.time()
            task.downloaded_bytes = done
            task.progress = done / total * 100
            samples.append((now, done))
            while len(samples) > 1 and now - samples[0][0] > 3:
                samples.popleft()
            dur = now - samples[0][0]
            if dur > 0:
                task.speed = ((done - samples[0][1]) / dur) / (1024 * 1024)

        if self._stopped(task):
            return True
        sequential = not task.segmented and not resuming
        fresh = sequential and not os.path.getsize(task.filepath)
        seq_validator = None
        seq_total = 0
        if sequential and not fresh:
            try:
                seq_validator, seq_total = load_transfer_meta(task.filepath, task.output_id)
            except IOError as exc:
                self._update_download_failed(task, exc)
                return True
            if seq_total and total != seq_total:
                self._update_download_failed(
                    task, RemoteFileChanged(
                        f"Remote file size changed from {seq_total} to {total} bytes. "
                        "Your partial file was kept."
                    )
                )
                return True
        task.segmented = True
        self.trigger_history_save()
        try:
            finished = SegmentedDownload(
                url, task.filepath, total, connections=connections, headers=headers,
                should_stop=lambda: self._stopped(task),
                on_progress=on_progress, limiter=self.limiter, sequential_partial=sequential,
                validator=seq_validator, source_url=task.link, probe_meta=probe_meta,
                expected_total=seq_total, expected_output_id=task.output_id,
                check_resume=lambda current, ranges, final_url: self._check_host_resume(
                    task, url, headers, current, total, ranges, final_url),
            ).run()
        except RangeIgnored as e:
            task.speed = 0
            if fresh and not self._stopped(task):
                plan = removal_plan(task)
                if plan.drop_empty_checkpoint(task):
                    self.trigger_history_save()
                else:
                    self._keep_partial_and_restart(task)
                return False
            self._update_download_failed(task, e)
            return True
        except Exception as e:
            task.speed = 0
            if (isinstance(e, urllib.error.HTTPError) and e.code == 416
                    and not e.headers.get("Content-Range") and not self._stopped(task)):
                e.close()
                self._keep_partial_and_restart(task)
                return False
            self._update_download_failed(task, e)
            return True
        task.speed = 0
        if not finished:
            # Progress is saved beside the file; Start/Resume continues it.
            task.status = "Cancelled" if task.cancel_flag else "Paused"
            return True
        remove_owned_meta(task.filepath, task.output_id)
        task.segmented = False
        task.downloaded_bytes = total
        task.progress = 100
        task.status = "Completed"
        task.error_message = ""
        self.trigger_history_save()
        return True

    def _update_download_failed(self, task, exc, *, allow_retry=True):
        refused = refused_form_transfer(task, exc)
        if isinstance(exc, urllib.error.HTTPError):
            exc.close()
        logging.error("Direct download error for task %s (%s)",
                      task.uid, type(exc).__name__)
        if task.cancel_flag or task.pause_flag:
            return
        if (allow_retry
                and not isinstance(exc, (RemoteFileChanged, DestinationChanged))
                and self.settings.get("auto_retry_errors", False) and task.retry_count < 3):
            task.retry_count += 1
            if refused and exc.code == 503:
                delay = 15 * 2 ** (task.retry_count - 1)
                retry_after = (exc.headers or {}).get("Retry-After", "").strip()
                if retry_after.isascii() and retry_after.isdigit() and len(retry_after) <= 8:
                    delay = max(delay, int(retry_after))
                task.retry_at = time.monotonic() + delay
            task.status = "Pending"
            task.error_message = ""
        else:
            task.status = "Error"
            what = "Update download" if getattr(task, "is_update", False) else "Download"
            if refused:
                host = source_label(task.link)
                task.error_message = (
                    f"{host} refused the download link (HTTP 401). Click Retry to request a fresh link."
                    if exc.code == 401 else
                    f"{host} is temporarily unavailable (HTTP 503). Try again later.")
            else:
                task.error_message = f"{what} failed. {format_error_message(exc)}"
        self.trigger_history_save()

    def _resolution_context(self, task):
        """Fresh WorkerContext for one resolution attempt.

        ``should_cancel`` is the worker's existing ``_stopped`` predicate,
        which includes pause/cancel flags and the scheduled cutoff. The browser
        service is the app's existing TurnstileSolver. Notifications drive the
        same status text as before.
        """
        def notify(waiting):
            task.status = ("Waiting for you to solve CAPTCHA" if waiting
                           else "Solving CAPTCHA...")

        return WorkerContext(
            should_cancel=lambda: self._stopped(task),
            browser=self.turnstile_solver,
            notify_user=notify,
        )

    def _maybe_auto_retry_resolution(self, task, error):
        if self._stopped(task):
            return
        if self.settings.get("auto_retry_errors", False) and task.retry_count < 3:
            task.retry_count += 1
            task.status = "Pending"
            task.error_message = ""
            logging.info(
                "Auto-retrying %s (attempt %s/3) after resolution failure",
                task.uid, task.retry_count)
        else:
            task.status = "Error"
            task.error_message = str(error)
        self.trigger_history_save()

    def _handle_resolution_error(self, task, error):
        if self._stopped(task):
            return
        if isinstance(error, ProviderTimeout):
            # CAPTCHA Timeout never auto-retries and never changes the counter.
            task.status = "CAPTCHA Timeout"
            task.error_message = str(error)
            self.trigger_history_save()
            return
        if isinstance(error, (FileUnavailable, TransientProviderError)):
            # Includes BrowserUnavailable and legacy BZZHR/FileKeeper
            # unavailable errors: optional worker retry, at most 3 retries.
            self._maybe_auto_retry_resolution(task, error)
            return
        # UnsupportedLink and any other typed provider error: do not retry.
        task.status = "Error"
        task.error_message = str(error)
        self.trigger_history_save()

    def _session_request(self, method, url, *, headers, cookies,
                         stream=False, timeout=None):
        """Compatibility wrapper over the shared redirect/cookie policy."""
        return request_with_safe_redirects(
            self.dl_session, method, url, headers=headers, cookies=cookies,
            stream=stream, timeout=timeout)

    def _download_session_file(self, task, dl_url):
        """Session-aware curl transport for browser-host links."""
        task.status = "Downloading"
        task.error_message = ""

        replacing = False
        committed = False
        try:
            if not os.path.exists(task.save_dir):
                try:
                    os.makedirs(task.save_dir, exist_ok=True)
                except Exception as e:
                    if self.settings.get("auto_retry_errors", False) and task.retry_count < 3:
                        task.retry_count += 1
                        task.status = "Pending"
                        task.error_message = ""
                        logging.info(
                            "Auto-retrying %s (attempt %s/3) after directory error",
                            task.uid, task.retry_count)
                    else:
                        task.status = "Error"
                        task.error_message = (
                            f"Failed to create save directory '{task.save_dir}'. "
                            f"{format_error_message(e)}")
                    self.trigger_history_save()
                    return

            if self._stopped(task):
                return
            headers = {}
            if getattr(task, '_dl_user_agent', None):
                headers['User-Agent'] = task._dl_user_agent
            cookies = dict(getattr(task, '_dl_cookies', {}) or {})

            # Some hosts reject HEAD while accepting the actual ranged GET. Only
            # trust Content-Length when the HEAD request itself succeeded.
            total_size = 0
            head_has_length = False
            head_status = 0
            head_headers = {}
            head_final_url = dl_url
            head_req = self._session_request(
                "HEAD", dl_url, headers=headers, cookies=cookies)
            try:
                head_status = head_req.status_code
                head_headers = dict(head_req.headers or {})
                head_final_url = response_final_url(head_req, dl_url)
                if 200 <= head_req.status_code < 300:
                    raw_head_cl = get_header(head_req.headers, 'content-length')
                    if not encoded_body(head_req.headers) and raw_head_cl is not None and str(raw_head_cl).strip() != "":
                        try:
                            total_size = int(str(raw_head_cl).strip())
                            if total_size < 0:
                                total_size = 0
                            else:
                                head_has_length = True
                        except (TypeError, ValueError):
                            total_size = 0
                    # Code-only links (Gofile uses /d/<code>) have no file
                    # extension yet. Take the server's file name before the
                    # destination is reserved, just like the direct downloader.
                    if needs_server_filename(task):
                        server_name = filename_from_content_disposition(
                            head_req.headers.get("content-disposition"))
                        if server_name and server_name != task.filename:
                            task.filename = server_name
                            task.filepath = os.path.normpath(
                                os.path.join(task.save_dir, server_name))
                            self.trigger_history_save()
            finally:
                close = getattr(head_req, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:
                        pass
            if self._stopped(task):
                return
            self._reserve(task)
            if self._stopped(task):
                return
            initial_size = 0
            if os.path.exists(task.filepath):
                initial_size = os.path.getsize(task.filepath)
            original_stamp = file_stamp(task.filepath)
            original_size = initial_size
            original_progress = task.progress
            old_output_id = task.output_id
            stored_validator, stored_total = load_transfer_meta(task.filepath, task.output_id)
            if head_has_length and stored_total and total_size != stored_total:
                raise RemoteFileChanged(
                    f"Remote file size changed from {stored_total} to {total_size} bytes. "
                    "Your partial file was kept."
                )
            if head_has_length and initial_size > 0 and total_size < initial_size:
                raise RemoteFileChanged(
                    f"The partial file was {initial_size} bytes but the server file "
                    f"is {total_size} bytes. File kept. Review it before using Force Redownload."
                )
            if stored_total and initial_size > stored_total:
                raise RemoteFileChanged(
                    f"The partial file ({initial_size} bytes) exceeds the recorded download size "
                    f"({stored_total} bytes). Your partial file was kept."
                )
            legacy_partial = bool(initial_size > 0 and stored_validator is None)
            task.total_bytes = total_size or stored_total

            if (initial_size and stored_validator and head_has_length and total_size == stored_total
                    and parse_strong_etag(get_header(head_headers, "ETag")) == stored_validator.etag):
                stored_validator = self._check_host_resume(
                    task, dl_url, headers, stored_validator, stored_total,
                    [(0, initial_size)], head_final_url, cookies=cookies)
                if self._stopped(task):
                    return
            if head_has_length and initial_size > 0 and initial_size == total_size:
                can_complete = True
                if stored_validator is not None:
                    head_etag = parse_strong_etag(get_header(head_headers, "ETag"))
                    if stored_validator.etag is not None and head_etag is None:
                        if get_header(head_headers, "ETag") is not None:
                            raise RemoteFileChanged(
                                "Remote file changed since the download started. Your partial file was kept."
                            )
                        # HEAD omitted ETag; do not take unverified shortcut — fall through to GET/416.
                        can_complete = False
                    else:
                        bind_or_verify(
                            stored_validator,
                            status=head_status,
                            headers=head_headers,
                            final_url=head_final_url,
                            source_url=task.link,
                            sent_if_range=False,
                            has_local_bytes=True,
                            legacy_partial=legacy_partial,
                        )
                if can_complete:
                    require_destination(task.filepath, task.output_id, original_stamp)
                    remove_owned_meta(task.filepath, task.output_id)
                    task.downloaded_bytes = total_size
                    task.progress = 100
                    task.status = "Completed"
                    task.error_message = ""
                    return

            resume_header = headers.copy()
            mode = 'wb'
            sent_if_range = False
            if initial_size > 0:
                resume_header['Range'] = f'bytes={initial_size}-'
                ir = if_range_value(stored_validator)
                if ir is not None:
                    resume_header['If-Range'] = ir
                    sent_if_range = True
                mode = 'ab'

            response = self._session_request(
                "GET", dl_url, headers=resume_header, cookies=cookies, stream=True)
            if (initial_size and response.status_code == 416 and
                    not response.headers.get("content-range")):
                response.close()
                if self._stopped(task):
                    return
                self._keep_partial_and_restart(task)
                initial_size, mode = 0, "wb"
                original_stamp = file_stamp(task.filepath)
                original_size = 0
                original_progress = 0.0
                old_output_id = task.output_id
                stored_validator = None
                stored_total = 0
                legacy_partial = False
                sent_if_range = False
                response = self._session_request(
                    "GET", dl_url, headers=headers, cookies=cookies, stream=True)
            with contextlib.closing(response) as r:
                final_url = response_final_url(r, dl_url)
                if r.status_code == 416 and initial_size > 0:
                    server_total = content_range_total(r.headers.get('content-range', ''))
                    if stored_total and server_total and server_total != stored_total:
                        raise RemoteFileChanged(
                            f"Remote file size changed from {stored_total} to {server_total} bytes. "
                            "Your partial file was kept."
                        )
                    if server_total and initial_size == server_total:
                        if stored_validator is not None:
                            raw_etag = get_header(r.headers, "ETag")
                            if stored_validator.etag is not None and raw_etag is None:
                                probe_headers = {**headers, "Range": "bytes=0-0", "If-Range": if_range_value(stored_validator)}
                                probe_resp = self._session_request(
                                    "GET", dl_url, headers=probe_headers, cookies=cookies, stream=True
                                )
                                with contextlib.closing(probe_resp) as pr:
                                    if pr.status_code not in (200, 206):
                                        raise RemoteFileChanged(
                                            f"Could not verify completed download (HTTP {pr.status_code}). Your file was kept."
                                        )
                                    if pr.status_code == 206:
                                        cr = parse_content_range(get_header(pr.headers, "Content-Range"))
                                        if not cr or cr[2] != initial_size:
                                            raise RemoteFileChanged(
                                                "Remote file size changed before completion could be verified. Your file was kept."
                                            )
                                    elif pr.status_code == 200:
                                        cl = get_header(pr.headers, "Content-Length")
                                        if cl is not None:
                                            try:
                                                parsed_cl = int(str(cl).strip())
                                            except ValueError as exc:
                                                raise RemoteFileChanged(
                                                    "Could not verify completed download size. Your file was kept."
                                                ) from exc
                                            if parsed_cl != initial_size:
                                                raise RemoteFileChanged(
                                                    "Remote file size changed before completion could be verified. Your file was kept."
                                                )
                                    bind_or_verify(
                                        stored_validator,
                                        status=pr.status_code,
                                        headers=pr.headers,
                                        final_url=response_final_url(pr, dl_url),
                                        source_url=task.link,
                                        sent_if_range=True,
                                        has_local_bytes=True,
                                        legacy_partial=legacy_partial,
                                    )
                            else:
                                bind_or_verify(
                                    stored_validator,
                                    status=416,
                                    headers=r.headers,
                                    final_url=final_url,
                                    source_url=task.link,
                                    sent_if_range=sent_if_range,
                                    has_local_bytes=True,
                                    legacy_partial=legacy_partial,
                                )
                        require_destination(task.filepath, task.output_id, original_stamp)
                        remove_owned_meta(task.filepath, task.output_id)
                        task.total_bytes = initial_size
                        task.downloaded_bytes = initial_size
                        task.progress = 100
                        task.speed = 0
                        task.status = "Completed"
                        task.error_message = ""
                        self.trigger_history_save()
                        return
                    if server_total and initial_size > server_total:
                        raise RemoteFileChanged(
                            f"The partial file was {initial_size} bytes but the server file "
                            f"is {server_total} bytes. File kept. Review it before using Force Redownload.")
                if r.status_code not in (200, 206):
                    if r.status_code in (403, 503):
                        logging.error(
                            "Session download rejected with HTTP %s for task %s",
                            r.status_code, task.uid)

                    if self.settings.get("auto_retry_errors", False) and task.retry_count < 3:
                        task.retry_count += 1
                        task.status = "Pending"
                        task.error_message = ""
                        logging.info(
                            "Auto-retrying %s (attempt %s/3) after HTTP %s",
                            task.uid, task.retry_count, r.status_code)
                    else:
                        task.status = "Error"
                        task.error_message = (
                            f"Download request failed. Server returned HTTP {r.status_code}.")
                    return

                active_validator = bind_or_verify(
                    stored_validator,
                    allow_staged_full_body=bool(stored_total),
                    status=r.status_code,
                    headers=r.headers,
                    final_url=final_url,
                    source_url=task.link,
                    sent_if_range=sent_if_range,
                    has_local_bytes=bool(initial_size > 0),
                    legacy_partial=legacy_partial,
                )
                write_offset, expected = session_response_plan(
                    r.status_code, r.headers, original_size,
                    expected_total=stored_total,
                    allow_wildcard=active_validator.verified,
                )
                if (not encoded_body(r.headers) and head_has_length
                        and (total_size > 0 or original_size > 0 or stored_total > 0)
                        and expected and expected != total_size):
                    raise RemoteFileChanged(
                        f"Remote file size changed from {total_size} to {expected} bytes. "
                        "Your partial file was kept."
                    )
                task.total_bytes = (
                    (expected or stored_total)
                    if encoded_body(r.headers)
                    else (expected or total_size or stored_total)
                )
                replacing = bool(original_size > 0 and write_offset == 0)
                if self._stopped(task):
                    return
                if replacing:
                    task.downloaded_bytes = 0
                    start_time = time.time()
                    speed_samples = deque([(start_time, 0)])
                    with staged_replacement(task.filepath, old_output_id, original_stamp) as (f, commit):
                        for chunk in r.iter_content(chunk_size=8192*8):
                            if self._stop_replacement(task, original_size, stored_total, original_progress):
                                return
                            if chunk:
                                self.limiter.consume(len(chunk))
                                task.downloaded_bytes = write_staged_chunk(
                                    f, chunk, task.downloaded_bytes, task.total_bytes
                                )
                                now = time.time()
                                speed_samples.append((now, task.downloaded_bytes))
                                while len(speed_samples) > 1 and now - speed_samples[0][0] > 3:
                                    speed_samples.popleft()
                                window_start, window_bytes = speed_samples[0]
                                window_duration = now - window_start
                                if window_duration > 0:
                                    task.speed = (
                                        (task.downloaded_bytes - window_bytes) / window_duration
                                    ) / (1024 * 1024)
                                if task.total_bytes > 0:
                                    task.progress = min(
                                        100.0, (task.downloaded_bytes / task.total_bytes) * 100)
                        raw_cl = get_header(r.headers, "Content-Length")
                        has_cl = (
                            (not encoded_body(r.headers))
                            and raw_cl is not None
                            and str(raw_cl).strip() != ""
                        )
                        mismatch_cls = RemoteFileChanged if not has_cl else IOError
                        result = commit(
                            task.total_bytes, min_size=original_size, size_mismatch_cls=mismatch_cls,
                            should_stop=lambda: self._stop_replacement(
                                task, original_size, stored_total, original_progress),
                        )
                        if result is None:
                            return
                        size, new_output_id = result
                        committed = True
                        replacing = False
                        task.output_id = new_output_id
                        task.downloaded_bytes = size
                        task.total_bytes = size
                        task.progress = 100
                        task.speed = 0
                    self.trigger_history_save()
                    remove_owned_meta(task.filepath, old_output_id)
                else:
                    save_transfer_meta(
                        task.filepath, task.output_id, active_validator,
                        total=task.total_bytes or stored_total,
                    )
                    task.downloaded_bytes = write_offset

                    start_time = time.time()
                    # Keep a short history instead of reporting only the latest
                    # half-second burst of socket data.
                    speed_samples = deque([(start_time, task.downloaded_bytes)])

                    with open_destination(task.filepath, task.output_id, original_stamp, write_offset) as f:
                        for chunk in r.iter_content(chunk_size=8192*8):
                            if self._stopped(task) and task.pause_flag:
                                task.status = "Paused"
                                task.speed = 0
                                return
                            if task.cancel_flag:
                                task.status = "Cancelled"
                                task.speed = 0
                                return

                            if chunk:
                                self.limiter.consume(len(chunk))
                                f.write(chunk)
                                size = len(chunk)
                                task.downloaded_bytes += size

                                now = time.time()

                                speed_samples.append((now, task.downloaded_bytes))
                                while len(speed_samples) > 1 and now - speed_samples[0][0] > 3:
                                    speed_samples.popleft()
                                window_start, window_bytes = speed_samples[0]
                                window_duration = now - window_start
                                if window_duration > 0:
                                    task.speed = (
                                        (task.downloaded_bytes - window_bytes) / window_duration
                                    ) / (1024 * 1024)
                                if task.total_bytes > 0:
                                    task.progress = min(
                                        100.0, (task.downloaded_bytes / task.total_bytes) * 100)

                    task.downloaded_bytes = check_size(task.filepath, task.total_bytes)
                    remove_owned_meta(task.filepath, task.output_id)
                    task.total_bytes = task.downloaded_bytes
                task.progress = 100
                task.speed = 0
                task.status = "Completed"
                task.error_message = ""
                self.trigger_history_save()

        except Exception as e:
            if replacing:
                task.downloaded_bytes = original_size
                task.total_bytes = stored_total or task.total_bytes
                task.progress = original_progress
            logging.error("Session download error for task %s (%s)",
                          task.uid, type(e).__name__)
            if not task.cancel_flag and not task.pause_flag:
                if (not committed
                        and not isinstance(e, (RemoteFileChanged, DestinationChanged))
                        and self.settings.get("auto_retry_errors", False) and task.retry_count < 3):
                    task.retry_count += 1
                    task.status = "Pending"
                    task.error_message = ""
                    logging.info(
                        "Auto-retrying %s (attempt %s/3)",
                        task.uid, task.retry_count)
                else:
                    task.status = "Error"
                    task.error_message = f"Download failed. {format_error_message(e)}"
                self.trigger_history_save()

    def download_worker(self, task):
        # Session data belongs to exactly one attempt. Clear stale state before
        # any early return so a failed re-resolution cannot leave an old signed
        # URL reachable through Copy Direct Link.
        task.verified_set = None
        task._dl_url = None
        task._dl_cookies = None
        task._dl_user_agent = None

        # App updates bypass host resolution and never get task._dl_url.
        if getattr(task, "is_update", False):
            if self._stopped(task):
                return
            self._download_direct_file(task)
            return

        if self._stopped(task):  # before resolution
            return

        try:
            registry = getattr(self, "registry", None) or default_registry()
            provider = registry.lookup(task.link)
            if provider.resolution_kind is ResolutionKind.BROWSER:
                if self._stopped(task):
                    return
                task.status = "Solving CAPTCHA..."
            resolved = ensure_declared_mode(
                provider,
                provider.resolve(task.link, self._resolution_context(task)))
        except OperationCancelled:
            # Cancellation wins; status is already Paused/Cancelled and this
            # is never retried.
            return
        except ProviderError as error:
            self._handle_resolution_error(task, error)
            return
        except Exception as error:
            if self._stopped(task):
                return
            logging.error(
                "Unexpected resolution failure for task %s (%s)",
                task.uid, type(error).__name__)
            task.status = "Error"
            task.error_message = "Could not get the direct download link."
            self.trigger_history_save()
            return

        if self._stopped(task):  # after resolution, before transfer
            return

        # Normal resolved tasks only (updates returned above).
        task._dl_url = resolved.url
        if resolved.mode is TransferMode.DIRECT:
            self._download_direct_file(task, resolved.url)
            return

        task._dl_cookies = dict(resolved.cookies)
        task._dl_user_agent = resolved.user_agent
        self._download_session_file(task, resolved.url)

if __name__ == "__main__":
    app = QApplication(sys.argv)

    # Single-instance guard: prevent two copies from corrupting shared state
    _background_launch = "--background" in sys.argv
    # Lives next to the settings/history files it protects, so it is per-user
    # (a shared /tmp would let one user's instance block another's).
    _lock_path = os.path.expanduser("~/.platinumspoon.lock")
    # If something else created a directory at our lock path, use a fallback so
    # QLockFile's LockFailedError cannot be confused with a real running instance.
    if os.path.isdir(_lock_path):
        _lock_path = os.path.expanduser("~/.platinumspoon2.lock")
    _lock = QLockFile(_lock_path)
    _lock.setStaleLockTime(30 * 1000)  # treat locks older than 30 s (after a crash) as stale
    if not _lock.tryLock(0):
        if _lock.error() == QLockFile.LockError.LockFailedError:
            # Another live instance owns the lock.
            if not _background_launch:
                from PyQt6.QtWidgets import QMessageBox
                msg = QMessageBox()
                msg.setWindowTitle("PlatinumSpoon")
                msg.setText("PlatinumSpoon is already running.\nPlease use the existing instance.")
                msg.setIcon(QMessageBox.Icon.Warning)
                msg.exec()
            sys.exit(1)
        # Permission / unknown error — can't create the lock file but no other instance
        # is confirmed running, so allow the app to start in degraded (unprotected) mode.

    # Load settings to apply initial theme
    initial_settings = load_settings()
    apply_theme(app, initial_settings.get("theme", "Dark"))
    
    # Determine base directory for assets
    if hasattr(sys, '_MEIPASS'):
        base_dir = sys._MEIPASS
    else:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        
    # Show splash screen
    splash_pixmap = QPixmap(os.path.join(base_dir, "PlatinumSpoon.png"))
    
    # If the image is extremely large, scale it down for the splash screen
    if not splash_pixmap.isNull():
        if splash_pixmap.width() > 600 or splash_pixmap.height() > 400:
            splash_pixmap = splash_pixmap.scaled(600, 400, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            
    splash = QSplashScreen(splash_pixmap, Qt.WindowType.WindowStaysOnTopHint)
    splash.show()
    
    # Allow Qt events to process so the splash screen renders immediately
    app.processEvents()
    
    # Setup window and load things while splash is visible
    window = MainWindow()
    update_success_marker = os.environ.get("PLATINUMSPOON_UPDATE_SUCCESS_MARKER")
    if update_success_marker:
        try:
            with open(update_success_marker, "w", encoding="utf-8") as marker:
                marker.write("PlatinumSpoon started successfully.\n")
        except OSError:
            pass
    
    # After 1 second (1000 ms), close splash and show main window
    QTimer.singleShot(1000, splash.close)
    QTimer.singleShot(1000, window.show)
    
    sys.exit(app.exec())
