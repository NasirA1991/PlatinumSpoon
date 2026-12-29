"""File ownership and transfer checks shared by desktop and CLI downloads."""
from dataclasses import dataclass
import json
import os
import stat
import re
import threading

from segmented import state_path, parse_content_range

_destination_lock = threading.Lock()


def file_identity(path):
    stat = os.stat(path, follow_symlinks=False)
    return [stat.st_dev, stat.st_ino]


def file_stamp(path):
    """Identify a regular file without following a final symlink."""
    try:
        info = os.stat(path, follow_symlinks=False)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _owned_checkpoint(path, stamp, owner):
    if not stamp or not stamp[1] or stamp[2] > 1024 * 1024:
        return False
    try:
        with open(path, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (info.st_dev, info.st_ino) != stamp[:2]:
                return False
            data = json.loads(stream.read(stamp[2]))
        return (isinstance(data, dict) and data.get("output_id") == owner
                and data.get("checkpoint_id") == list(stamp[:2]))
    except (OSError, ValueError, RecursionError):
        return False


@dataclass(frozen=True)
class RemovalPlan:
    """A review snapshot. A proposed filename alone grants no ownership."""
    path: str
    output: tuple | None
    checkpoint: tuple | None
    owns_output: bool
    owns_checkpoint: bool

    @property
    def targets(self):
        files = []
        if self.owns_output:
            files.append((self.path, self.output))
        if self.owns_checkpoint:
            files.append((state_path(self.path), self.checkpoint))
        return files

    def drop_empty_checkpoint(self, task):
        """Return to sequential mode only if no range data has been written."""
        with _destination_lock:
            if (not self.owns_output or not self.owns_checkpoint or self.output[2]
                    or removal_plan(task) != self):
                return False
            os.remove(state_path(self.path))
            task.segmented = False
            return True

    def remove(self, task):
        with _destination_lock:
            if removal_plan(task) != self:
                raise OSError("Download files changed. Review them again.")
            for path, stamp in self.targets:
                if file_stamp(path) != stamp:
                    raise OSError("Download files changed. Review them again.")
                os.remove(path)


def removal_plan(task):
    path = task.filepath
    output = file_stamp(path)
    checkpoint = file_stamp(state_path(path))
    owner = task.output_id
    owned = bool(output and output[1] and list(output[:2]) == owner)
    state_owned = bool(task.segmented and owner and
                       _owned_checkpoint(state_path(path), checkpoint, owner))
    return RemovalPlan(path, output, checkpoint, owned, state_owned)


def reserve_destination(task, *, fresh=False):
    """Claim an empty output exclusively, or resume the same task's own file."""
    with _destination_lock:
        path = task.filepath
        if not fresh and task.output_id and os.path.isfile(path) and not os.path.islink(path):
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


def encoded_body(headers):
    encoding = headers.get("content-encoding") or headers.get("Content-Encoding")
    return bool(encoding and encoding.strip().lower() != "identity")


def session_response_plan(status, headers, offset):
    # curl decodes compressed bodies. Some servers ignore Accept-Encoding.
    if encoded_body(headers):
        if status == 206:
            raise IOError("Cannot resume a compressed range. The partial file was kept.")
        if status == 200:
            return 0, 0
    return response_plan(status, headers, offset)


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
