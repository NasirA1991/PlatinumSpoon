#!/usr/bin/env python3
"""Regenerate the README screenshots from the real Qt UI (offscreen, demo data).

Run from the repository root:
    python scripts/generate_screenshots.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import platinumspoon as P  # noqa: E402
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPixmap  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv[:1])
TMP = tempfile.mkdtemp(prefix="platinumspoon-shots-")
P.get_settings_path = lambda: os.path.join(TMP, "settings.json")
P.get_history_path = lambda: os.path.join(TMP, "history.json")

GB = 1024 ** 3
MB = 1024 ** 2
SAVE_DIR = "/home/user/Downloads"


def new_window(size_unit="Auto"):
    # Each screenshot starts from a clean queue/settings state (the temp files
    # are shared otherwise, so a previous window's history would be reloaded).
    for path in (P.get_settings_path(), P.get_history_path()):
        try:
            os.remove(path)
        except OSError:
            pass
    settings = P.load_settings()
    settings["theme"] = "Dark"
    settings["size_unit"] = size_unit
    settings["default_save_dir"] = SAVE_DIR
    settings["show_warning_dialog"] = False
    settings["skip_delete_confirmation"] = True
    settings["auto_retry_errors"] = False
    P.save_settings(settings)
    P.apply_theme(APP, "Dark")
    win = P.MainWindow()
    win.resize(1360, 900)
    win.dir_input.setText(SAVE_DIR)
    win.size_unit = size_unit
    return win


def add_task(win, folder, filename, status, total, done, *, speed=0.0,
             added_minutes=0, error="", selected=False, extract_progress=None):
    task = P.DownloadTask(f"https://fuckingfast.co/demo#{filename}", SAVE_DIR, folder)
    task.filename = filename
    task.filepath = os.path.join(task.save_dir, filename)
    task.total_bytes = total
    task.downloaded_bytes = done
    task.progress = (done / total * 100) if total else 0.0
    task.status = status
    task.speed = speed
    task.added_at = time.time() - added_minutes * 60
    task.error_message = error
    task.is_selected = selected
    task.extract_progress = extract_progress
    win.add_task_to_ui(task)
    return task


def settle(win):
    for _ in range(8):
        APP.processEvents()
        time.sleep(0.05)
    win.update_ui()
    for _ in range(8):
        APP.processEvents()
        time.sleep(0.05)


def with_titlebar(pix):
    """Prepend a rendered window title bar (offscreen grabs have no OS frame)."""
    w, h = pix.width(), pix.height()
    bar_h = 34
    out = QPixmap(w, h + bar_h)
    out.fill(QColor("#1c2128"))
    p = QPainter(out)
    p.fillRect(0, 0, w, bar_h, QColor("#1f242d"))
    p.setPen(QColor("#2d3442"))
    p.drawLine(0, bar_h - 1, w, bar_h - 1)
    icon = QPixmap(str(ROOT / "PlatinumSpoon.png")).scaled(
        22, 22, Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation)
    p.drawPixmap(10, 6, icon)
    p.setPen(QColor("#e6edf3"))
    p.setFont(QFont("Sans", 10))
    p.drawText(40, 23, f"PlatinumSpoon {P.CURRENT_VERSION}")
    p.setPen(QPen(QColor("#9aa4b2"), 1.5))
    bx = w - 110
    p.drawLine(bx, 17, bx + 10, 17)
    p.drawRect(bx + 40, 12, 10, 10)
    p.drawLine(bx + 82, 12, bx + 92, 22)
    p.drawLine(bx + 92, 12, bx + 82, 22)
    p.drawPixmap(0, bar_h, pix)
    p.end()
    return out


def save(win, name, crop=None):
    settle(win)
    pix = win.grab()
    if crop is not None:
        pix = pix.copy(*crop)
    pix = with_titlebar(pix)
    out = ROOT / "assets" / name
    pix.save(str(out))
    print("wrote", out.relative_to(ROOT))


def build_main_window():
    """Screenshot 1: queue with mixed batch states and the new Added column."""
    win = new_window()
    # Active batch (deep-blue parent bar).
    add_task(win, "MARVEL Tokon Fighting Souls",
             "MARVEL_Tokon_Fighting_Souls_--_fitgirl-repacks.site_--_.part01.rar",
             "Downloading", 2 * GB, int(1.15 * GB), speed=18.4, added_minutes=2, selected=True)
    add_task(win, "MARVEL Tokon Fighting Souls",
             "MARVEL_Tokon_Fighting_Souls_--_fitgirl-repacks.site_--_.part02.rar",
             "Pending", 2 * GB, int(0.40 * GB), added_minutes=2, selected=True)
    add_task(win, "MARVEL Tokon Fighting Souls",
             "MARVEL_Tokon_Fighting_Souls_--_fitgirl-repacks.site_--_.part03.rar",
             "Queued", 2 * GB, 0, added_minutes=2, selected=True)
    # Completed batches (dark-green parent bars).
    add_task(win, "Qliphan in Providences Shadow",
             "Qliphan_in_Providences_Shadow_--_fitgirl-repacks.site_--_.rar",
             "Completed", int(1.0 * GB), int(1.0 * GB), added_minutes=48)
    add_task(win, "Dragon Shelter",
             "Dragon_Shelter_--_fitgirl-repacks.site_--_.rar",
             "Completed", int(425 * MB), int(425 * MB), added_minutes=95)
    # Another active batch, queued behind the first.
    add_task(win, "God of War III Remastered",
             "God_of_War_III_Remastered_--_fitgirl-repacks.site_--_.part01.rar",
             "Downloading", 2 * GB, int(1.57 * GB), speed=22.3, added_minutes=130, selected=True)
    add_task(win, "God of War III Remastered",
             "God_of_War_III_Remastered_--_fitgirl-repacks.site_--_.part02.rar",
             "Pending", 2 * GB, int(0.26 * GB), added_minutes=130, selected=True)
    # Error batch (shows the error colour).
    add_task(win, "The Last of Us Part II Remastered",
             "The_Last_of_Us_Part_II_Remastered_--_fitgirl-repacks.site_--_.part01.rar",
             "Error", 2 * GB, 0, added_minutes=185,
             error="Download request failed. Server returned HTTP 403.")
    for i in range(win.tree.topLevelItemCount()):
        win.tree.topLevelItem(i).setExpanded(False)
    win.tree.setColumnWidth(0, 380)
    win.tree.setColumnWidth(7, 150)
    win.show()
    save(win, "screenshot1.png")
    win.close()


def build_ingest_window():
    """Screenshot 2: paste/import area."""
    win = new_window()
    win.text_links.setPlainText(
        "https://fuckingfast.co/qf81x6ahztk3#God_of_War_III_Remastered_--_fitgirl-repacks.site_--_.part01.rar\n"
        "https://fuckingfast.co/9kukiv1gu38l#God_of_War_III_Remastered_--_fitgirl-repacks.site_--_.part02.rar\n"
        "https://fuckingfast.co/q71gj1udvadk#God_of_War_III_Remastered_--_fitgirl-repacks.site_--_.part03.rar\n"
        "https://fuckingfast.co/cpk2sv6m5n20#God_of_War_III_Remastered_--_fitgirl-repacks.site_--_.part04.rar"
    )
    win.show()
    settle(win)
    save(win, "screenshot2.png", crop=(0, 0, 1100, 300))
    win.close()


def build_expanded_window():
    """Screenshot 3: expanded batch with mixed task states and progress colours."""
    win = new_window()
    folder = "God of War III Remastered"
    add_task(win, folder,
             "God_of_War_III_Remastered_--_fitgirl-repacks.site_--_.part01.rar",
             "Downloading", 2 * GB, int(1.57 * GB), speed=22.3, added_minutes=4, selected=True)
    add_task(win, folder,
             "God_of_War_III_Remastered_--_fitgirl-repacks.site_--_.part02.rar",
             "Pending", 2 * GB, int(0.26 * GB), added_minutes=4, selected=True)
    add_task(win, folder,
             "God_of_War_III_Remastered_--_fitgirl-repacks.site_--_.part03.rar",
             "Pending", 2 * GB, int(0.18 * GB), added_minutes=4, selected=True)
    add_task(win, folder,
             "God_of_War_III_Remastered_--_fitgirl-repacks.site_--_.part04.rar",
             "Pending", 2 * GB, 0, added_minutes=4, selected=True)
    add_task(win, folder,
             "God_of_War_III_Remastered_--_fitgirl-repacks.site_--_.part05.rar",
             "Pending", 2 * GB, 0, added_minutes=4, selected=True)
    add_task(win, folder, "fg-optional-bonus-videos.part1.rar", "Paused", int(500 * MB), 0)
    add_task(win, folder, "fg-optional-bonus-videos.part2.rar", "Paused", int(500 * MB), 0)
    add_task(win, folder, "fg-optional-bonus-videos.part3.rar", "Paused", int(500 * MB), 0)
    add_task(win, "Dragon Shelter", "Dragon_Shelter_--_fitgirl-repacks.site_--_.rar",
             "Completed", int(425 * MB), int(425 * MB), added_minutes=95)
    win.tree.topLevelItem(0).setExpanded(True)
    win.tree.topLevelItem(1).setExpanded(False)
    win.tree.setColumnWidth(0, 380)
    win.tree.setColumnWidth(7, 150)
    win.tree.setCurrentItem(win.tasks[0].tree_item)
    win.show()
    save(win, "screenshot3.png")
    win.close()


if __name__ == "__main__":
    (ROOT / "assets").mkdir(exist_ok=True)
    build_main_window()
    build_ingest_window()
    build_expanded_window()
    print("done")
