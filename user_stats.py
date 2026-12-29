"""Lifetime download statistics and portable settings/statistics backups.

Kept Qt-free so the logic can be unit-tested headlessly. The statistics are
cumulative and survive task/file deletion: a completed download adds its full
size to ``total_downloaded_bytes`` once, and the counter is persisted
immediately.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time

BACKUP_FORMAT = "platinumspoon-state-backup"
BACKUP_VERSION = 1


def empty_stats():
    return {
        "total_downloaded_bytes": 0,
        "completed_downloads": 0,
        "first_download_at": 0.0,
        "last_download_at": 0.0,
    }


def _non_negative_int(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _timestamp(value):
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 0.0


def normalize_stats(raw):
    raw = raw if isinstance(raw, dict) else {}
    return {
        "total_downloaded_bytes": _non_negative_int(
            raw.get("total_downloaded_bytes", 0)),
        "completed_downloads": _non_negative_int(
            raw.get("completed_downloads", 0)),
        "first_download_at": _timestamp(raw.get("first_download_at", 0.0)),
        "last_download_at": _timestamp(raw.get("last_download_at", 0.0)),
    }


def load_stats(path):
    """Load statistics from ``path``; a missing/corrupt file starts at zero."""
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return normalize_stats(json.load(f))
    except Exception:
        logging.warning("Could not read statistics file %s", path, exc_info=True)
    return empty_stats()


def atomic_write_json(path, payload):
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(
        prefix=".platinumspoon-state-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=4)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, path)
        # Persist the rename as well as the file on supporting filesystems.
        if hasattr(os, "O_DIRECTORY"):
            try:
                directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            except OSError:
                # Some filesystems do not support syncing a directory.
                logging.debug("Directory sync unavailable after atomic save.")
    except Exception:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def save_stats(stats, path):
    try:
        atomic_write_json(path, normalize_stats(stats))
        return True
    except Exception:
        logging.exception("Failed to save statistics to %s", path)
        return False


def record_completed(stats, total_bytes, timestamp=None):
    """Return new stats with one completed download added."""
    result = normalize_stats(stats)
    size = _non_negative_int(total_bytes)
    now = time.time() if timestamp is None else _timestamp(timestamp)
    if now <= 0:
        now = time.time()
    result["total_downloaded_bytes"] += size
    result["completed_downloads"] += 1
    if not result["first_download_at"] or now < result["first_download_at"]:
        result["first_download_at"] = now
    result["last_download_at"] = max(result["last_download_at"], now)
    return result


def seed_from_completed(stats, downloads):
    """Seed stats from ``(bytes, timestamp)`` pairs, e.g. existing history."""
    result = normalize_stats(stats)
    for total_bytes, timestamp in downloads:
        result = record_completed(result, total_bytes, timestamp)
    return result


def build_backup(settings, stats, app_version=None):
    return {
        "format": BACKUP_FORMAT,
        "version": BACKUP_VERSION,
        "app_version": app_version or "",
        "exported_at": time.time(),
        "settings": validate_settings(settings),
        "stats": normalize_stats(stats),
    }


def write_backup(path, settings, stats, app_version=None):
    atomic_write_json(
        path, build_backup(settings, stats, app_version=app_version))


def read_backup(path):
    """Read and validate a backup, returning ``(settings, stats)``."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except OSError as e:
        raise ValueError(f"Could not read the backup file: {e}") from e
    except json.JSONDecodeError as e:
        raise ValueError("The file is not valid JSON.") from e

    if not isinstance(raw, dict) or raw.get("format") != BACKUP_FORMAT:
        raise ValueError(
            "This is not a PlatinumSpoon settings and statistics backup.")
    version = raw.get("version")
    if type(version) is not int or version < 1 or version > BACKUP_VERSION:
        raise ValueError(
            "This backup was created by a newer or unsupported version.")
    settings = raw.get("settings")
    if not isinstance(settings, dict):
        raise ValueError("The backup does not contain valid settings.")
    return validate_settings(settings), validated_stats(raw.get("stats"))


def validated_stats(raw):
    import math
    if not isinstance(raw, dict):
        raise ValueError("Missing statistics.")
    for key, default in empty_stats().items():
        value = raw.get(key)
        if (type(value) not in (int, float) or value < 0 or value > 2**63 - 1
                or not math.isfinite(value) or (type(default) is int and type(value) is not int)
                or (type(default) is float and value > 253402300799)):
            raise ValueError(f"Invalid statistic: {key}")
    return normalize_stats(raw)


def validate_settings(settings):
    """Only import known portable preferences. Never import a pending installer."""
    import datetime
    import scheduler

    bounds = {"max_workers": (1, 10), "max_connections": (1, 16),
              "captcha_timeout": (5, 120), "bandwidth_limit": (0, 1000),
              "bandwidth_limit_bytes": (0, 1_048_576_000)}
    flags = {"extract_after_download", "auto_retry_errors", "show_solver_browser",
             "skip_delete_confirmation", "show_warning_dialog", "start_with_windows",
             "close_to_tray", "desktop_notifications", "arrange_reversed"}
    choices = {"theme": ("Dark", "Light", "Navy", "Coffee", "Plum", "Nord", "Pine", "Linen"),
               "size_unit": ("Auto", "KB", "MB", "GB", "TB"),
               "arrange_by": ("File Name", "Folder", "Status", "Progress",
                              "Speed", "ETA", "Size", "Added", "None")}
    result = {}
    for key, value in settings.items():
        if key in bounds:
            low, high = bounds[key]
            valid = type(value) is int and low <= value <= high
        elif key in flags:
            valid = type(value) is bool
        elif key in choices:
            valid = value in choices[key]
        elif key in ("default_save_dir", "window_geometry"):
            valid = isinstance(value, str) and "\x00" not in value
            if key == "window_geometry":
                valid = valid and value.isascii()
        elif key == "column_widths":
            valid = isinstance(value, dict) and all(
                k in "0123456789" and len(k) == 1 and type(v) is int and 0 <= v <= 100000
                for k, v in value.items())
        elif key == "schedule":
            if not isinstance(value, dict):
                raise ValueError("Invalid schedule.")
            plan = scheduler.default_schedule()
            plan.update({k: v for k, v in value.items() if k in plan or k == "targets"})
            targets = plan.get("targets")
            valid = (all(type(plan[k]) is bool for k in ("enabled", "wake_timer", "keep_awake"))
                     and plan["recurrence"] in ("once", "weekly")
                     and isinstance(plan["days"], list)
                     and all(type(day) is int and 0 <= day <= 6 for day in plan["days"])
                     and (targets is None or (isinstance(targets, list) and
                          all(isinstance(uid, str) for uid in targets)))
                     and all(isinstance(plan[k], str) for k in ("start", "end", "date")))
            if valid:
                for field in ("start", "end"):
                    scheduler.parse_hhmm(plan[field])
                if plan["date"] or plan["recurrence"] == "once":
                    datetime.date.fromisoformat(plan["date"])
            value = plan
        else:
            continue
        if not valid:
            raise ValueError(f"Invalid preference: {key}")
        result[key] = value
    return result


def save_settings_copy(path, settings):
    # Never revive an old installer prompt from a fallback copy.
    copy = {k: v for k, v in settings.items() if k != "pending_update"}
    try:
        atomic_write_json(os.fspath(path) + ".recovery", copy)
    except OSError:
        logging.warning("Could not refresh settings recovery copy.")


def persist_restore(settings_path, stats_path, settings, stats, old_settings):
    """Only change live state after both writes succeed."""
    atomic_write_json(settings_path, settings)
    try:
        atomic_write_json(stats_path, stats)
    except OSError:
        atomic_write_json(settings_path, old_settings)
        raise
    save_settings_copy(settings_path, settings)
