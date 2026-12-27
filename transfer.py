"""File ownership and transfer checks shared by desktop and CLI downloads."""
import os
import re
import threading

from segmented import state_path, parse_content_range

_destination_lock = threading.Lock()


def file_identity(path):
    stat = os.stat(path, follow_symlinks=False)
    return [stat.st_dev, stat.st_ino]


def reserve_destination(task):
    """Claim an empty output exclusively, or resume the same task's own file."""
    with _destination_lock:
        path = task.filepath
        if task.output_id and os.path.isfile(path) and not os.path.islink(path):
            if file_identity(path) == task.output_id:
                if task.segmented and not os.path.isfile(state_path(path)):
                    raise IOError("Missing progress file. Use Force Redownload to restart.")
                return
        # A server-provided name must never occupy a checkpoint path.
        if path.lower().endswith(".segments.json"):
            path += ".download"
        stem, ext = os.path.splitext(path)
        index = 0
        while True:
            candidate = path if not index else f"{stem} ({index}){ext}"
            if not os.path.lexists(state_path(candidate)):
                try:
                    with open(candidate, "xb"):
                        pass
                except FileExistsError:
                    pass
                else:
                    task.filepath = candidate
                    task.filename = os.path.basename(candidate)
                    task.output_id = file_identity(candidate)
                    task.segmented = False
                    task.downloaded_bytes = task.total_bytes = task.progress = 0
                    return
            index += 1


def response_plan(status, headers, offset):
    """Return the safe write offset and full size for an open-ended GET."""
    if status == 200:
        length = int(headers.get("content-length") or 0)
        if length < 0:
            raise IOError("Negative Content-Length")
        return 0, length
    if status == 206:
        cr = parse_content_range(headers.get("content-range"))
        if cr:
            start, end, total = cr
            if start in (0, offset) and start <= end and (not total or end + 1 == total):
                return start, total or end + 1
    raise IOError(f"Unexpected HTTP {status} or invalid range at byte {offset}")


def check_size(path, expected):
    size = os.path.getsize(path)
    if expected and size != expected:
        raise IOError(f"Downloaded {size} bytes, expected {expected}")
    return size


def redact_sensitive_text(text):
    """Remove URLs and credential-like fields from user-facing error text."""
    text = re.sub(r"(?i)https?://\S+", "[URL]", str(text or ""))
    text = re.sub(
        r"(?i)\b(authorization|cookie|token|signature|sig|password|secret|"
        r"api[_-]?key)\b\s*[:=].*",
        "[redacted]", text)
    return text.replace(os.path.expanduser("~"), "~")


def diagnostic_text(task):
    """Only the selected task's error. Never copy raw logs or signed URLs."""
    error = redact_sensitive_text(task.error_message)
    return f"Status: {task.status}\nError: {error or 'No error recorded.'}"
