"""Multi-connection (segmented) HTTP downloads.

Kept Qt-free (stdlib only) so it can be unit-tested headlessly. A file is split
into byte ranges fetched in parallel, each written straight into its place in
one file. On Windows that file is made sparse first, so writing at a far offset
doesn't make NTFS zero-fill everything before it. Progress lives in a small
"<file>.segments.json" next to the download, so pause and app restarts resume
where every segment stopped.
"""
from dataclasses import dataclass
import errno
import json
import os
import re
import socket
import ssl
import stat
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

from remote_validator import (
    RemoteFileChanged, RemoteValidator, ValidatorState,
    bind_or_verify, extract_headers_validator, get_header,
    if_range_value, response_final_url, sync_parent_dir,
)

STATE_SUFFIX = ".segments.json"
MIN_SEGMENT = 4 * 1024 * 1024  # never split work into pieces smaller than this
CHUNK = 64 * 1024
# Statuses a host uses to say "too many connections"; the download carries on
# with fewer instead of failing.
THROTTLE_CODES = (429, 503)
# The link itself is gone (expired/removed): stop now instead of retrying.
FATAL_CODES = (401, 403, 404, 410, 416)
MAX_WORKER_FAILURES = 5

_FATAL_LOCAL_ERRNOS = frozenset(
    getattr(errno, name)
    for name in (
        "ENOSPC", "EDQUOT", "EROFS", "EFBIG", "EIO", "EACCES", "EPERM",
        "ENOENT", "ENOTDIR", "EISDIR", "EBADF", "EMFILE", "ENFILE",
        "ENAMETOOLONG",
    )
    if hasattr(errno, name)
)


class DestinationChanged(IOError):
    """The original partial no longer matches the destination."""


class _FatalLocalError(Exception):
    """Internal marker wrapping an unrecoverable local filesystem error."""

    def __init__(self, cause):
        super().__init__(str(cause))
        self.cause = cause


def _is_fatal_local_error(exc):
    if isinstance(exc, _FatalLocalError):
        return True
    if isinstance(exc, (urllib.error.URLError, ConnectionError, TimeoutError,
                        ssl.SSLError, socket.gaierror, socket.herror)):
        return False
    return isinstance(exc, OSError) and getattr(exc, "errno", None) in _FATAL_LOCAL_ERRNOS


class RangeNotSupported(Exception):
    """The server ignored a Range request, so the file can't be segmented."""


class RangeIgnored(RangeNotSupported):
    """A full body was sent instead of the requested byte range."""


def state_path(path):
    return path + STATE_SUFFIX


@dataclass(frozen=True)
class ProbeResult:
    total: int
    accepts_ranges: bool
    etag: str | None = None
    last_modified: str | None = None
    final_url: str | None = None
    raw_etag: str | None = None
    status: int = 200


def probe_metadata(url, headers=None, timeout=30):
    """Probe size, range support, and validator metadata via bytes=0-0."""
    req = urllib.request.Request(url, headers={**(headers or {}), "Range": "bytes=0-0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        status = getattr(r, "status", 200) or 200
        cr = parse_content_range(r.headers.get("Content-Range"))
        etag, lm = extract_headers_validator(r.headers)
        raw_etag = get_header(r.headers, "ETag")
        final_url = response_final_url(r, url)
        if status == 206 and cr and cr[2] > 0:
            return ProbeResult(
                total=cr[2], accepts_ranges=True, etag=etag,
                last_modified=lm, final_url=final_url,
                raw_etag=raw_etag, status=status,
            )
        try:
            total = int(r.headers.get("Content-Length") or 0)
        except ValueError:
            total = 0
        return ProbeResult(
            total=total, accepts_ranges=False, etag=etag,
            last_modified=lm, final_url=final_url,
            raw_etag=raw_etag, status=status,
        )


def probe(url, headers=None, timeout=30):
    """(total_size, accepts_ranges) from a 1-byte Range request. total_size is
    0 when the server doesn't say."""
    res = probe_metadata(url, headers=headers, timeout=timeout)
    return res.total, res.accepts_ranges


_CONTENT_RANGE_RE = re.compile(r"bytes\s+(\d+)-(\d+)/(\d+|\*)\s*$", re.IGNORECASE)


def parse_content_range(value):
    """(start, end, total) from a Content-Range header; total is 0 for '*'.
    Returns None when the header is missing or malformed."""
    m = _CONTENT_RANGE_RE.match((value or "").strip())
    if not m:
        return None
    start = int(m.group(1))
    end = int(m.group(2))
    if start > end:
        return None
    raw_total = m.group(3)
    if raw_total == "*":
        return start, end, 0
    total = int(raw_total)
    if total <= 0 or end >= total:
        return None
    return start, end, total


def content_range_total(value):
    """Total size from a normal Content-Range or a 416's `bytes */total`."""
    m = re.search(r"/\s*(\d+)\s*$", (value or "").strip())
    return int(m.group(1)) if m else 0


def _make_sparse(f):
    """Mark an open file sparse on Windows (no-op elsewhere, or where the
    filesystem can't, e.g. FAT/exFAT). Other OSes leave holes on their own."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        import msvcrt
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.DeviceIoControl.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
            wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        k32.DeviceIoControl.restype = wintypes.BOOL
        returned = wintypes.DWORD()
        FSCTL_SET_SPARSE = 0x000900C4
        k32.DeviceIoControl(msvcrt.get_osfhandle(f.fileno()), FSCTL_SET_SPARSE,
                            None, 0, None, 0, ctypes.byref(returned), None)
    except Exception:
        pass


class BandwidthLimiter:
    """Shared bytes-per-second budget across all transfers."""

    def __init__(self, bytes_per_second):
        self.rate = bytes_per_second
        self.lock = threading.Lock()
        self.next_time = time.monotonic()

    def set_rate(self, rate):
        with self.lock:
            self.rate = rate
            self.next_time = time.monotonic()

    def consume(self, n, stop=None):
        with self.lock:
            if self.rate <= 0:
                return
            now = time.monotonic()
            start = max(now, self.next_time)
            self.next_time = start + n / self.rate
            wait = self.next_time - now
        if wait > 0:
            (stop.wait if stop is not None else time.sleep)(wait)


class _Segment:
    __slots__ = ("start", "end", "pos", "owner")

    def __init__(self, start, end, pos=None):
        self.start, self.end = start, end
        self.pos = start if pos is None else pos
        self.owner = None

    @property
    def remaining(self):
        return max(0, self.end - self.pos)


class SegmentedDownload:
    """Download url into path over up to `connections` parallel Range requests.

    run() blocks until the file is complete (returns True) or should_stop()
    turns true (returns False, with progress saved for the next run). It raises
    if the download can't continue. on_progress(downloaded_bytes) is called a
    few times a second from the thread calling run()."""

    def __init__(self, url, path, total, connections=4, headers=None,
                 should_stop=None, on_progress=None, bytes_per_second=0, timeout=30,
                 limiter=None, sequential_partial=False,
                 validator=None, source_url=None, probe_meta=None, expected_total=0,
                 expected_output_id=None, check_resume=None):
        self._check_resume = check_resume
        self.url, self.path, self.total = url, path, total
        self._expected_output_id = expected_output_id
        self._expected_total = int(expected_total or 0)
        self.connections = max(1, int(connections))
        self.headers = dict(headers or {})
        self.should_stop = should_stop or (lambda: False)
        self.on_progress = on_progress or (lambda n: None)
        self.timeout = timeout
        self.throttle = limiter or BandwidthLimiter(bytes_per_second)
        self.sequential_partial = sequential_partial
        # Lock hierarchy: ALWAYS acquire _state_io_lock BEFORE lock (never reverse).
        self._state_io_lock = threading.Lock()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self._validator_persisted = threading.Event()
        self._validator_binding_claimed = False
        self._initial_validator = validator
        self._source_url = source_url if source_url is not None else url
        self._probe_meta = probe_meta
        self.validator = validator or RemoteValidator()
        self._legacy_partial = False
        self.segments = []
        self.max_active = self.connections
        self.active = 0
        self.errors = []
        self._fatal_error = None

    def _signal_stop(self):
        """Stop all workers and wake any waiters blocked on validator persistence."""
        self.stop.set()
        self._validator_persisted.set()

    def _record_fatal(self, exc):
        """Record a fatal error under self.lock without letting later sibling
        errors mask the root cause."""
        self.errors.append(exc)
        if self._fatal_error is None:
            self._fatal_error = exc

    def _reconcile_probe_meta(self):
        if self._probe_meta is None:
            return
        pm = self._probe_meta
        if pm.total and pm.total != self.total:
            raise RemoteFileChanged(
                f"Remote file size changed from {self.total} to {pm.total} bytes. "
                "Your partial file was kept."
            )
        probe_headers = {}
        if pm.raw_etag is not None:
            probe_headers["ETag"] = pm.raw_etag
        elif pm.etag is not None:
            probe_headers["ETag"] = pm.etag
        if pm.last_modified is not None:
            probe_headers["Last-Modified"] = pm.last_modified
        has_bytes = self._legacy_partial or any(s.pos > s.start for s in self.segments)
        # If probe omitted an ETag on a fresh/unbound transfer, leave UNBOUND so
        # the first worker's 206 response can atomically bind (or mark UNVALIDATED).
        if self.validator.state is ValidatorState.UNBOUND and pm.etag is None:
            return
        if (has_bytes and self._check_resume and pm.etag and pm.etag == self.validator.etag):
            self.validator = self._check_resume(
                self.validator, [(s.start, s.pos) for s in self.segments], pm.final_url)
            if self.should_stop():
                return
        self.validator = bind_or_verify(
            self.validator,
            status=pm.status,
            headers=probe_headers,
            final_url=pm.final_url or self.url,
            source_url=self._source_url,
            sent_if_range=False,
            has_local_bytes=has_bytes,
            legacy_partial=self._legacy_partial,
        )

    def _verify_complete_remote(self):
        """Validate already-complete checkpoints before _finish() deletes state."""
        if self._probe_meta is not None:
            return
        if self.validator.etag is None:
            return
        req_headers = {
            **self.headers,
            "Range": "bytes=0-0",
            "If-Range": if_range_value(self.validator),
        }
        req = urllib.request.Request(self.url, headers=req_headers)
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            status = getattr(r, "status", 200) or 200
            if status not in (200, 206):
                raise RemoteFileChanged(
                    f"Could not verify completed download (HTTP {status}). Your file was kept."
                )
            if status == 206:
                cr = parse_content_range(r.headers.get("Content-Range"))
                if not cr or cr[2] != self.total:
                    raise RemoteFileChanged(
                        "Remote file size changed before completion could be verified. Your file was kept."
                    )
            elif status == 200:
                cl = r.headers.get("Content-Length")
                if cl is not None:
                    try:
                        parsed_cl = int(cl.strip())
                    except ValueError as exc:
                        raise RemoteFileChanged(
                            "Could not verify completed download size. Your file was kept."
                        ) from exc
                    if parsed_cl != self.total:
                        raise RemoteFileChanged(
                            "Remote file size changed before completion could be verified. Your file was kept."
                        )
            self.validator = bind_or_verify(
                self.validator,
                status=status,
                headers=r.headers,
                final_url=response_final_url(r, self.url),
                source_url=self._source_url,
                sent_if_range=True,
                has_local_bytes=True,
                legacy_partial=self._legacy_partial,
            )

    # -- state ---------------------------------------------------------------
    def _load_state(self):
        """Only explicitly sequential files have a contiguous prefix."""
        self._checkpoint_output_id = None
        size = os.path.getsize(self.path) if os.path.exists(self.path) else 0
        checkpoint = state_path(self.path)
        if not os.path.lexists(checkpoint):
            if size and (not self.sequential_partial or size > self.total):
                raise IOError("Unverified partial file. Move it aside before restarting.")
            if self._expected_total and self._expected_total != self.total:
                raise RemoteFileChanged(
                    f"Remote file size changed from {self._expected_total} to {self.total} bytes. "
                    "Your partial file was kept."
                )
            self.segments = [_Segment(0, self.total, size)] if self.total else []
            if size > 0:
                if self._initial_validator is not None:
                    self.validator = self._initial_validator
                    self._legacy_partial = not self._initial_validator.verified
                else:
                    self.validator = RemoteValidator()
                    self._legacy_partial = True
            else:
                self.validator = self._initial_validator or RemoteValidator()
                self._legacy_partial = False
            self._reconcile_probe_meta()
            return
        try:
            with open(checkpoint, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or not os.path.isfile(self.path):
                raise ValueError
            # Older checkpoints predate ownership metadata. Never silently
            # downgrade a malformed or mismatched identity to a legacy one.
            if "output_id" in data:
                saved_id = data["output_id"]
                st = os.stat(self.path, follow_symlinks=False)
                if (not isinstance(saved_id, list) or len(saved_id) != 2
                        or any(type(x) is not int for x in saved_id)
                        or saved_id != [st.st_dev, st.st_ino]):
                    raise ValueError
                self._checkpoint_output_id = saved_id
            if (type(data.get("total")) is not int
                    or data["total"] != self.total or size > self.total
                    or not isinstance(data["segments"], list)):
                if (type(data.get("total")) is int
                        and data["total"] > 0 and data["total"] != self.total
                        and size <= data["total"]
                        and isinstance(data.get("segments"), list)):
                    raise RemoteFileChanged(
                        f"Remote file size changed from {data['total']} to {self.total} bytes. "
                        "Your partial file was kept."
                    )
                raise ValueError
            cursor = 0
            plan = []
            for start, end, pos in sorted(data["segments"]):
                if (any(type(x) is not int for x in (start, end, pos))
                        or start != cursor or not start < end <= self.total
                        or not start <= pos <= end or (pos > start and pos > size)):
                    raise ValueError
                plan.append(_Segment(start, end, pos))
                cursor = end
            if cursor != self.total:
                raise ValueError
            raw_validator = data.get("validator")
            if raw_validator is not None:
                loaded_val = RemoteValidator.from_dict(raw_validator)
                self._legacy_partial = (
                    not loaded_val.verified and any(s.pos > s.start for s in plan)
                )
            else:
                loaded_val = RemoteValidator()
                self._legacy_partial = any(s.pos > s.start for s in plan)
            self.segments = plan
            self.validator = loaded_val
        except RemoteFileChanged:
            raise
        except (ValueError, TypeError, KeyError) as exc:
            raise IOError("Invalid download checkpoint. Use Force Redownload to restart.") from exc
        self._reconcile_probe_meta()

    def _save_state(self):
        # Serialize snapshot + temp write + fsync + replace + parent dir sync so
        # concurrent binder/monitor saves cannot overwrite newer state out of order.
        with self._state_io_lock:
            with self.lock:
                data = {
                    "total": self.total,
                    "segments": [[s.start, s.end, s.pos] for s in self.segments],
                }
                if self.validator.state is not ValidatorState.UNBOUND:
                    data["validator"] = self.validator.to_dict()
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(self.path)))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    # Optional ownership metadata for cleanup. Legacy checkpoints
                    # still resume, but their filenames alone cannot authorize deletion.
                    checkpoint = os.fstat(f.fileno())
                    data["output_id"] = self._output_id
                    data["checkpoint_id"] = [checkpoint.st_dev, checkpoint.st_ino]
                    json.dump(data, f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, state_path(self.path))
                sync_parent_dir(state_path(self.path))
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)

    def downloaded(self):
        with self.lock:
            return sum(s.pos - s.start for s in self.segments)

    # -- planning --------------------------------------------------------------
    def _split(self, seg):
        """Give the second half of seg's remaining bytes to a new segment, or
        None if what's left is too small to be worth another connection."""
        if seg.remaining < 2 * MIN_SEGMENT:
            return None
        mid = seg.pos + seg.remaining // 2
        new = _Segment(mid, seg.end)
        seg.end = mid
        self.segments.append(new)
        return new

    def _claim(self, worker):
        """Next piece of work for a worker: an unowned unfinished segment, or
        half of the busiest one (work stealing). Called with the lock held."""
        if self.active > self.max_active:
            return None
        free = [s for s in self.segments if s.owner is None and s.remaining > 0]
        if free:
            seg = max(free, key=lambda s: s.remaining)
        else:
            busy = [s for s in self.segments if s.remaining > 0]
            seg = self._split(max(busy, key=lambda s: s.remaining)) if busy else None
        if seg is not None:
            seg.owner = worker
        return seg

    # -- workers ---------------------------------------------------------------
    def _fetch(self, seg, worker, fh):
        with self.lock:
            req_start = seg.pos
            req_end = seg.end
            cur_validator = self.validator
        if req_start >= req_end:
            return
        req_headers = {**self.headers, "Range": f"bytes={req_start}-{req_end - 1}"}
        if_range = if_range_value(cur_validator)
        sent_if_range = if_range is not None
        if sent_if_range:
            req_headers["If-Range"] = if_range
        req = urllib.request.Request(self.url, headers=req_headers)
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            status = getattr(r, "status", 200) or 200
            final_url = response_final_url(r, self.url)
            if status == 200:
                with self.lock:
                    has_bytes = self._legacy_partial or any(s.pos > s.start for s in self.segments)
                    if sent_if_range or self.validator.etag is not None:
                        bind_or_verify(
                            self.validator,
                            status=status,
                            headers=r.headers,
                            final_url=final_url,
                            source_url=self._source_url,
                            sent_if_range=sent_if_range,
                            has_local_bytes=has_bytes,
                            legacy_partial=self._legacy_partial,
                        )
                raise RangeIgnored("Server ignored the requested byte range.")
            cr = parse_content_range(r.headers.get("Content-Range"))
            if status != 206 or not cr:
                raise RangeNotSupported(f"server answered {status} to a range request")
            cr_start, cr_end, cr_total = cr
            # Validate against req_end (not live seg.end, which may shrink via
            # concurrent work stealing while urlopen is in flight).
            if cr_start != req_start or cr_total != self.total or cr_end < cr_start or cr_end >= req_end:
                raise RangeNotSupported(
                    f"inconsistent Content-Range for bytes {req_start}-{req_end - 1}/{self.total}")
            expected_len = cr_end - cr_start + 1
            cl_header = r.headers.get("Content-Length")
            if cl_header is not None:
                try:
                    content_length = int(cl_header.strip())
                except ValueError:
                    raise RangeNotSupported(f"invalid Content-Length {cl_header!r}")
                if content_length != expected_len:
                    raise RangeNotSupported(
                        f"Content-Length {content_length} disagrees with Content-Range length {expected_len}")
            # Atomic validator bind/verify + persistence-before-first-write barrier.
            must_persist = False
            with self.lock:
                has_bytes = self._legacy_partial or any(s.pos > s.start for s in self.segments)
                new_val = bind_or_verify(
                    self.validator,
                    status=status,
                    headers=r.headers,
                    final_url=final_url,
                    source_url=self._source_url,
                    sent_if_range=sent_if_range,
                    has_local_bytes=has_bytes,
                    legacy_partial=self._legacy_partial,
                )
                if (self.validator.state is ValidatorState.UNBOUND
                        and new_val.state is not ValidatorState.UNBOUND):
                    self.validator = new_val
                    if not self._validator_persisted.is_set() and not self._validator_binding_claimed:
                        self._validator_binding_claimed = True
                        must_persist = True
                else:
                    self.validator = new_val
            if must_persist:
                persisted = False
                try:
                    self._save_state()
                    persisted = True
                except OSError as exc:
                    raise _FatalLocalError(exc) from exc
                finally:
                    if not persisted:
                        # Must set stop BEFORE waking waiters so no sibling passes the barrier.
                        self.stop.set()
                    self._validator_persisted.set()
            elif not self._validator_persisted.is_set():
                self._validator_persisted.wait()
                if self.stop.is_set():
                    return
            response_end = cr_end + 1
            while not self.stop.is_set():
                with self.lock:
                    target_end = min(seg.end, response_end)
                    want = min(CHUNK, target_end - seg.pos)
                if want <= 0:
                    return  # delivered the promised (possibly capped) range, or tail was split away
                data = r.read(want)
                if self.stop.is_set():
                    return
                if not data:
                    with self.lock:
                        short = seg.pos < min(seg.end, response_end)
                    if short:
                        raise ConnectionError("connection closed before the range was complete")
                    return
                self.throttle.consume(len(data), self.stop)
                if self.stop.is_set():
                    return
                with self.lock:
                    # seg.end may have shrunk meanwhile (split); never write past seg.end or response_end.
                    target_end = min(seg.end, response_end)
                    n = min(len(data), max(0, target_end - seg.pos))
                    offset = seg.pos
                    # Hold the plan lock until the write commits so a split cannot race it.
                    if n > 0:
                        try:
                            fh.seek(offset)
                            if fh.write(data[:n]) != n:
                                raise IOError("Short file write")
                        except OSError as exc:
                            raise _FatalLocalError(exc) from exc
                        seg.pos += n

    def _check_output(self, stream=None):
        try:
            info = os.stat(self.path, follow_symlinks=False)
        except FileNotFoundError as exc:
            raise DestinationChanged("The download destination was moved.") from exc
        if not info.st_ino:
            raise DestinationChanged("Cannot verify download ownership on this filesystem.")
        if not stat.S_ISREG(info.st_mode) or [info.st_dev, info.st_ino] != self._output_id:
            raise DestinationChanged("The download destination was replaced.")
        if stream is not None and not os.path.samestat(info, os.fstat(stream.fileno())):
            raise DestinationChanged("The download destination changed during open.")
        return info

    def _worker(self, worker):
        failures = 0
        counted = True
        seg = None
        try:
            if self.stop.is_set():
                return
            try:
                fh = open(self.path, "r+b", buffering=0)
            except OSError as e:
                with self.lock:
                    self._record_fatal(e)
                    self.active -= 1
                    counted = False
                self._signal_stop()
                return
            with fh:
                self._check_output(fh)
                while not self.stop.is_set():
                    with self.lock:
                        seg = self._claim(worker)
                        if seg is None:
                            self.active -= 1
                            counted = False
                            return
                    try:
                        self._fetch(seg, worker, fh)
                        failures = 0
                    except Exception as e:
                        fatal_local = _is_fatal_local_error(e)
                        err = e.cause if isinstance(e, _FatalLocalError) else e
                        code = getattr(err, "code", None)
                        if (fatal_local or isinstance(err, (RangeNotSupported, RemoteFileChanged))
                                or code in FATAL_CODES):
                            with self.lock:
                                seg.owner = None
                                seg = None
                                self._record_fatal(err)
                                self.active -= 1
                                counted = False
                            self._signal_stop()
                            return
                        with self.lock:
                            seg.owner = None
                            seg = None
                            self.errors.append(err)
                            if code in THROTTLE_CODES and self.max_active > 1 and self.active > 1:
                                # The host wants fewer connections: this worker bows
                                # out (only while another worker is left to finish
                                # its segment; otherwise it retries below).
                                self.max_active -= 1
                                self.active -= 1
                                counted = False
                                return
                        failures += 1
                        if failures >= MAX_WORKER_FAILURES:
                            with self.lock:
                                self.active -= 1
                                counted = False
                            return
                        self.stop.wait(min(2 ** failures, 15))
                        continue
                    with self.lock:
                        if seg.owner == worker:
                            seg.owner = None
                        seg = None
        except Exception as e:
            err = e.cause if isinstance(e, _FatalLocalError) else e
            with self.lock:
                self._record_fatal(err)
            self._signal_stop()
        finally:
            with self.lock:
                if seg is not None and seg.owner == worker:
                    seg.owner = None
                if counted:
                    self.active -= 1

    def run(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)) or ".", exist_ok=True)
        self._load_state()
        if self._check_resume and self.should_stop():
            return False
        # Sparse also for a partial file a single-connection run left behind.
        reserved = self._expected_output_id is not None or self._checkpoint_output_id is not None
        mode = "r+b" if reserved or os.path.exists(self.path) else "xb"
        with open(self.path, mode) as f:
            opened = os.fstat(f.fileno())
            self._output_id = [opened.st_dev, opened.st_ino]
            if (self._checkpoint_output_id is not None
                    and self._output_id != self._checkpoint_output_id):
                raise IOError("Invalid download checkpoint. Use Force Redownload to restart.")
            if self._expected_output_id is not None and self._output_id != list(self._expected_output_id):
                raise DestinationChanged("The reserved download destination was replaced.")
            self._check_output(f)
            _make_sparse(f)
        if not any(s.remaining for s in self.segments):
            self._verify_complete_remote()
            return self._finish()

        threads = []
        self._fatal_error = None
        save_error = None
        with self.lock:
            unfinished = sum(1 for s in self.segments if s.remaining)
            count = max(1, min(self.connections,
                               max(unfinished, sum(s.remaining for s in self.segments) // MIN_SEGMENT)))
            # Split evenly up front, so every connection starts with its own
            # range; work stealing then only balances the tail end.
            while sum(1 for s in self.segments if s.remaining) < count:
                if self._split(max(self.segments, key=lambda s: s.remaining)) is None:
                    break
        self._save_state()
        with self.lock:
            self.active = count
            self._validator_binding_claimed = False
            if self.validator.state is not ValidatorState.UNBOUND:
                self._validator_persisted.set()
            else:
                self._validator_persisted.clear()
        try:
            for i in range(count):
                try:
                    t = threading.Thread(target=self._worker, args=(i,), daemon=True)
                    t.start()
                except Exception:
                    with self.lock:
                        self.active -= (count - len(threads))
                    raise
                threads.append(t)

            last_save = time.monotonic()
            while not self.stop.is_set() and any(t.is_alive() for t in threads):
                if self.should_stop():
                    self._signal_stop()
                    break
                self.stop.wait(0.25)
                self.on_progress(self.downloaded())
                if not self.stop.is_set() and time.monotonic() - last_save > 1:
                    try:
                        self._save_state()
                    except OSError as exc:
                        save_error = exc
                        self._signal_stop()
                        break
                    last_save = time.monotonic()
        finally:
            self._signal_stop()
            for t in threads:
                t.join()
        self.on_progress(self.downloaded())

        if any(s.remaining for s in self.segments):
            if self._fatal_error is not None:
                if save_error is None:
                    try:
                        self._save_state()
                    except OSError:
                        pass
                raise self._fatal_error
            if save_error is not None:
                raise save_error
            if self.should_stop():
                self._save_state()
                return False
            self._save_state()
            raise self.errors[-1] if self.errors else ConnectionError("download stopped unexpectedly")
        if self._fatal_error is not None:
            raise self._fatal_error
        if save_error is not None:
            raise save_error
        return self._finish()

    def _finish(self):
        if self._check_output().st_size != self.total or self.downloaded() != self.total:
            raise IOError("Incomplete download. Saved progress retained.")
        try:
            os.remove(state_path(self.path))
            sync_parent_dir(state_path(self.path))
        except FileNotFoundError:
            pass
        return True
