"""File ownership and transfer checks shared by desktop and CLI downloads."""
import contextlib
import errno
from dataclasses import dataclass
import json
import os
import stat
import re
import tempfile
import threading

from segmented import DestinationChanged, state_path, parse_content_range
from remote_validator import (
    META_SUFFIX, RemoteFileChanged, get_header, is_owned_meta,
    meta_path, sync_parent_dir,
)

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
    meta: tuple | None = None
    owns_meta: bool = False

    @property
    def targets(self):
        files = []
        if self.owns_output:
            files.append((self.path, self.output))
        if self.owns_checkpoint:
            files.append((state_path(self.path), self.checkpoint))
        if self.owns_meta:
            files.append((meta_path(self.path), self.meta))
        return files

    def drop_empty_checkpoint(self, task):
        """Return to sequential mode only if no range data has been written."""
        with _destination_lock:
            if (not self.owns_output or not self.owns_checkpoint or self.output[2]
                    or removal_plan(task) != self):
                return False
            os.remove(state_path(self.path))
            sync_parent_dir(state_path(self.path))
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
                sync_parent_dir(path)


def removal_plan(task):
    path = task.filepath
    output = file_stamp(path)
    checkpoint = file_stamp(state_path(path))
    meta = file_stamp(meta_path(path))
    owner = task.output_id
    owned = bool(output and output[1] and list(output[:2]) == owner)
    state_owned = bool(task.segmented and owner and
                       _owned_checkpoint(state_path(path), checkpoint, owner))
    meta_owned = bool(owner and is_owned_meta(meta_path(path), meta, owner))
    return RemovalPlan(path, output, checkpoint, owned, state_owned, meta, meta_owned)


def reserve_destination(task, *, fresh=False):
    """Claim an empty output exclusively, or resume the same task's own file."""
    with _destination_lock:
        path = task.filepath
        if not fresh and task.output_id and os.path.isfile(path) and not os.path.islink(path):
            if file_identity(path) == task.output_id:
                if task.segmented and not os.path.isfile(state_path(path)):
                    raise IOError("Missing progress file. Use Force Redownload to restart.")
                return
        # A server-provided name must never occupy a checkpoint or sidecar path.
        lower = path.lower()
        if lower.endswith(".segments.json") or lower.endswith(META_SUFFIX):
            path += ".download"
        stem, ext = os.path.splitext(path)
        index = 0
        while True:
            candidate = path if not index else f"{stem} ({index}){ext}"
            if (not os.path.lexists(state_path(candidate))
                    and not os.path.lexists(meta_path(candidate))):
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


def require_destination(path, output_id, stamp):
    if (not stamp or not stamp[1] or not isinstance(output_id, (list, tuple))
            or stamp[:2] != tuple(output_id)
            or file_stamp(path) != stamp):
        raise DestinationChanged("The destination was moved, replaced or modified. Download stopped.")


@contextlib.contextmanager
def open_destination(path, output_id, stamp, offset):
    """Open only an existing reservation, without creating or truncating a file."""
    require_destination(path, output_id, stamp)
    flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "ab") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or (info.st_dev, info.st_ino) != stamp[:2]
                or info.st_size != offset):
            raise DestinationChanged("The destination changed before writing. Download stopped.")
        require_destination(path, output_id, stamp)
        yield stream
    current = file_stamp(path)
    if not current or current[:2] != stamp[:2]:
        raise DestinationChanged("The destination changed during download.")


def write_staged_chunk(stream, chunk, written, expected):
    """Bound temporary disk usage even for a decoded or lengthless response."""
    size = written + len(chunk)
    if expected and size > expected:
        raise RemoteFileChanged(
            f"Replacement exceeds the expected {expected} bytes. Your partial file was kept."
        )
    stream.write(chunk)
    return size


@contextlib.contextmanager
def staged_replacement(path, expected_output_id, expected_stamp):
    """Stream a full-body HTTP 200 replacement into a sibling temp file so an
    existing partial is never truncated before the replacement is verified."""
    require_destination(path, expected_output_id, expected_stamp)
    try:
        mode = os.stat(path, follow_symlinks=False).st_mode & 0o777
    except OSError as exc:
        raise DestinationChanged("Cannot verify the original partial file.") from exc
    parent = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp = tempfile.mkstemp(dir=parent)
    committed = False
    staged_id = None

    def owns_staging_file():
        current = file_stamp(tmp)
        return current and current[1] and current[:2] == staged_id

    try:
        f = os.fdopen(fd, "wb")
        try:
            opened = os.fstat(f.fileno())
            staged_id = (opened.st_dev, opened.st_ino)

            def commit(expected_size=0, *, min_size=0, size_mismatch_cls=IOError,
                       should_stop=None):
                """Return size and identity, or None if stopped before replacement."""
                nonlocal committed
                f.flush()
                info = os.fstat(f.fileno())
                size = info.st_size
                if expected_size and size != expected_size:
                    raise size_mismatch_cls(
                        f"Downloaded {size} bytes, expected {expected_size}. "
                        "Your partial file was kept."
                    )
                if not expected_size and min_size and size < min_size:
                    raise size_mismatch_cls(
                        f"The partial file was {min_size} bytes but the server sent only "
                        f"{size} bytes. Your partial file was kept."
                    )
                if hasattr(os, "fchmod"):
                    try:
                        os.fchmod(f.fileno(), mode)
                    except OSError as exc:
                        # Keep the private temporary file mode on unsupported mounts.
                        if exc.errno not in (errno.ENOTSUP, errno.ENOSYS, errno.EPERM):
                            raise
                os.fsync(f.fileno())
                f.close()
                with _destination_lock:
                    if should_stop is not None and should_stop():
                        return None
                    if not owns_staging_file():
                        raise DestinationChanged("The staged download was moved or replaced.")
                    require_destination(path, expected_output_id, expected_stamp)
                    os.replace(tmp, path)
                    committed = True
                sync_parent_dir(path)
                return size, list(staged_id)

            yield f, commit
        finally:
            if not f.closed:
                f.close()
    finally:
        if not committed:
            with _destination_lock:
                if owns_staging_file():
                    os.unlink(tmp)


def session_response_plan(status, headers, offset, *, expected_total=0, allow_wildcard=True):
    # curl decodes compressed bodies. Some servers ignore Accept-Encoding.
    if encoded_body(headers):
        if status == 206:
            raise IOError("Cannot resume a compressed range. The partial file was kept.")
        if status == 200:
            return 0, expected_total
    return response_plan(
        status, headers, offset,
        expected_total=expected_total, allow_wildcard=allow_wildcard,
    )


def response_plan(status, headers, offset, *, expected_total=0, allow_wildcard=True):
    """Return the safe write offset and full size for an open-ended GET."""
    if status == 200:
        raw_length = get_header(headers, "content-length")
        has_length = raw_length is not None and str(raw_length).strip() != ""
        if not has_length:
            return 0, expected_total
        try:
            length = int(str(raw_length).strip())
        except ValueError as exc:
            raise IOError(f"Invalid Content-Length {raw_length!r}") from exc
        if length < 0:
            raise IOError("Negative Content-Length")
        if expected_total and length != expected_total:
            raise RemoteFileChanged(
                f"Remote file size changed from {expected_total} to {length} bytes. "
                "Your partial file was kept."
            )
        if offset and length < offset:
            raise RemoteFileChanged(
                f"The partial file was {offset} bytes but the server file "
                f"is {length} bytes. Your partial file was kept."
            )
        return 0, length
    if status == 206:
        cr = parse_content_range(get_header(headers, "content-range"))
        if cr:
            start, end, total = cr
            if start in (0, offset) and start <= end:
                cl_raw = get_header(headers, "content-length")
                if cl_raw is not None:
                    try:
                        cl = int(str(cl_raw).strip())
                    except ValueError as exc:
                        raise IOError(f"Invalid Content-Length {cl_raw!r}") from exc
                    if cl != end - start + 1:
                        raise IOError(
                            f"Content-Length {cl} disagrees with Content-Range length {end - start + 1}"
                        )
                if total:
                    if expected_total and total != expected_total:
                        raise RemoteFileChanged(
                            f"Remote file size changed from {expected_total} to {total} bytes. "
                            "Your partial file was kept."
                        )
                    if end + 1 == total:
                        return start, total
                elif allow_wildcard and expected_total and end + 1 == expected_total:
                    return start, expected_total
                elif total == 0:
                    raise IOError(
                        "Cannot verify download completion from a wildcard Content-Range."
                    )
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
