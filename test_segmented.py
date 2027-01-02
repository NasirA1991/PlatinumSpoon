"""Headless checks for multi-connection downloads. Run: python test_segmented.py

Uses a local HTTP server that supports Range and can be made slow per
connection, throttling (503 above N connections), range-ignoring or 404.
"""
import builtins
import errno
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import segmented as S

DATA = os.urandom(16 * 1024 * 1024)


def serve(per_conn_rate=0, max_conns=0, ignore_range=False, status=None,
          max_range_bytes=0):
    """Start a server for DATA; returns (url, stats, server)."""
    stats = {"served": 0, "active": 0, "peak": 0, "rejected": 0, "responses": 0}
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_GET(self):
            if status:
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            with lock:
                if max_conns and stats["active"] >= max_conns:
                    stats["rejected"] += 1
                    reject = True
                else:
                    stats["active"] += 1
                    stats["peak"] = max(stats["peak"], stats["active"])
                    reject = False
            if reject:
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            try:
                rng = self.headers.get("Range")
                start, end = 0, len(DATA) - 1
                if rng and not ignore_range:
                    a, b = rng.split("=")[1].split("-")
                    start, end = int(a), (int(b) if b else len(DATA) - 1)
                    if max_range_bytes:
                        end = min(end, start + max_range_bytes - 1)
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(DATA)}")
                else:
                    self.send_response(200)
                with lock:
                    stats["responses"] += 1
                body = DATA[start:end + 1]
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
                step = 64 * 1024
                for i in range(0, len(body), step):
                    part = body[i:i + step]
                    self.wfile.write(part)
                    with lock:
                        stats["served"] += len(part)
                    if per_conn_rate:
                        time.sleep(len(part) / per_conn_rate)
            except (ConnectionError, OSError):
                pass  # client closed early (pause/split): fine
            finally:
                with lock:
                    stats["active"] -= 1

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/file.bin", stats, server


def _download(url, path, **kw):
    return S.SegmentedDownload(url, path, len(DATA), **kw).run()


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def test_probe():
    url, _, srv = serve()
    try:
        assert S.probe(url) == (len(DATA), True)
    finally:
        srv.shutdown()
    url, _, srv = serve(ignore_range=True)
    try:
        assert S.probe(url) == (len(DATA), False)
    finally:
        srv.shutdown()


def test_parallel_is_faster_and_identical():
    with tempfile.TemporaryDirectory() as d:
        times = {}
        for conns in (1, 4):
            url, stats, srv = serve(per_conn_rate=4 * 1024 * 1024)  # 4 MB/s per connection
            path = os.path.join(d, f"f{conns}.bin")
            t0 = time.time()
            try:
                assert _download(url, path, connections=conns) is True
            finally:
                srv.shutdown()
            times[conns] = time.time() - t0
            assert _read(path) == DATA
            assert not os.path.exists(S.state_path(path))
            assert stats["peak"] <= conns + 1, stats  # +1: the probe-less run never probes
            if conns == 4:
                assert stats["peak"] >= 3, stats
        assert times[4] < times[1] * 0.6, times  # ~3x faster normally; slack for a busy machine
        print(f"    1 connection {times[1]:.1f}s, 4 connections {times[4]:.1f}s")


def test_pause_and_resume():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "f.bin")
        url, stats, srv = serve(per_conn_rate=4 * 1024 * 1024)
        try:
            seen = []
            stop = lambda: bool(seen) and seen[-1] > 6 * 1024 * 1024
            assert _download(url, path, connections=4, should_stop=stop, on_progress=seen.append) is False
            assert os.path.exists(S.state_path(path))
            paused_at = seen[-1]
            assert 0 < paused_at < len(DATA)
            served_before = stats["served"]
            assert _download(url, path, connections=4) is True
        finally:
            srv.shutdown()
        assert _read(path) == DATA
        assert not os.path.exists(S.state_path(path))
        resumed = stats["served"] - served_before
        # Only the missing bytes. Slack covers data the server had pushed into
        # socket buffers at the pause; a restart would cost 6+ MB more.
        assert resumed <= len(DATA) - paused_at + 2 * 1024 * 1024, (resumed, len(DATA) - paused_at)


def test_resume_from_single_connection_partial():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "f.bin")
        with open(path, "wb") as f:
            f.write(DATA[:5 * 1024 * 1024])  # what the old one-connection path leaves
        url, stats, srv = serve()
        try:
            assert _download(url, path, connections=4, sequential_partial=True) is True
        finally:
            srv.shutdown()
        assert _read(path) == DATA
        # The first 5 MB weren't fetched again. ("served" also counts bytes the
        # unthrottled server pushed into socket buffers that were never read
        # after a split, hence the slack.)
        assert stats["served"] <= len(DATA) - 5 * 1024 * 1024 + 2 * 1024 * 1024, stats


def test_throttling_host_gets_fewer_connections():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "f.bin")
        url, stats, srv = serve(per_conn_rate=8 * 1024 * 1024, max_conns=2)
        try:
            assert _download(url, path, connections=6) is True
        finally:
            srv.shutdown()
        assert _read(path) == DATA
        assert stats["rejected"] > 0 and stats["peak"] <= 2, stats


def test_range_ignored_and_dead_links_fail_fast():
    with tempfile.TemporaryDirectory() as d:
        for kwargs, exc in (({"ignore_range": True}, S.RangeNotSupported), ({"status": 404}, Exception),
                            ({"status": 403}, urllib.error.HTTPError)):
            url, _, srv = serve(**kwargs)
            t0 = time.time()
            try:
                _download(url, os.path.join(d, "f.bin"), connections=4)
            except exc as e:
                assert time.time() - t0 < 5, (kwargs, time.time() - t0)
                assert not isinstance(e, AssertionError)
            else:
                raise AssertionError(f"no error for {kwargs}")
            finally:
                srv.shutdown()


def test_bandwidth_limit():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "f.bin")
        url, _, srv = serve()
        t0 = time.time()
        try:
            assert _download(url, path, connections=4, bytes_per_second=8 * 1024 * 1024) is True
        finally:
            srv.shutdown()
        elapsed = time.time() - t0
        assert elapsed >= 1.6, elapsed  # 16 MB at 8 MB/s ~ 2 s
        assert _read(path) == DATA


def test_content_range_parsers():
    assert S.parse_content_range("bytes 0-1048575/2097152000") == (0, 1048575, 2097152000)
    assert S.parse_content_range("bytes 100-199/*") == (100, 199, 0)
    assert S.parse_content_range("Bytes 100-199/200") == (100, 199, 200)
    assert S.parse_content_range(None) is None
    assert S.parse_content_range("") is None
    assert S.parse_content_range("bytes 0-10") is None
    assert S.parse_content_range("items 0-10/20") is None
    assert S.parse_content_range("bytes */200") is None
    assert S.content_range_total("bytes 0-99/200") == 200
    assert S.content_range_total("bytes */200") == 200
    assert S.content_range_total("bytes 0-99/*") == 0
    assert S.content_range_total("") == 0


def test_ambiguous_resume_preserves_files():
    from pathlib import Path
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "incomplete")
        state = Path(S.state_path(path))
        Path(path).write_bytes(bytes(32))
        for raw in (None, "{", '{"total":64,"segments":[[0,64,0]]}',
                    '{"total":32,"segments":[[0,8,8],[24,32,32]]}',
                    '{"total":32,"segments":[[0,32,33]]}',
                    '{"total":32,"segments":[[0,20,20],[15,32,32]]}'):
            if raw:
                state.write_text(raw)
            try:
                S.SegmentedDownload("unused", path, 32).run()
            except IOError:
                pass
            else:
                raise AssertionError(raw)
            assert Path(path).read_bytes() == bytes(32)
            assert not raw or state.read_text() == raw


def test_checkpoint_precedes_writes():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "new")
        transfer = S.SegmentedDownload("unused", path, 32)
        seen = []
        transfer._worker = lambda worker: seen.append(os.path.isfile(S.state_path(path)))
        try:
            transfer.run()
        except ConnectionError:
            pass
        assert seen == [True]


def _serve_custom(handler_fn):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_GET(self):
            handler_fn(self)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/file.bin", server


def test_capped_206_responses_complete_byte_for_byte():
    with tempfile.TemporaryDirectory() as d:
        # 16 MiB / 256 KiB = 64 capped 206 responses across 4 workers
        # (well beyond MAX_WORKER_FAILURES = 5 per worker).
        url, stats, srv = serve(max_range_bytes=256 * 1024)
        path = os.path.join(d, "capped.bin")
        dl = S.SegmentedDownload(url, path, len(DATA), connections=4)
        try:
            assert dl.run() is True
        finally:
            srv.shutdown()
        assert _read(path) == DATA
        assert not os.path.exists(S.state_path(path))
        assert dl.errors == []
        assert dl.active == 0
        assert stats["responses"] >= 64, stats

        # Capped 206 combined with sequential partial resume & work stealing.
        partial_size = 1 * 1024 * 1024
        url, stats, srv = serve(max_range_bytes=512 * 1024)
        path2 = os.path.join(d, "capped_partial.bin")
        with open(path2, "wb") as f:
            f.write(DATA[:partial_size])
        dl2 = S.SegmentedDownload(
            url, path2, len(DATA), connections=4, sequential_partial=True)
        try:
            assert dl2.run() is True
        finally:
            srv.shutdown()
        assert _read(path2) == DATA
        assert not os.path.exists(S.state_path(path2))
        assert dl2.errors == []
        assert dl2.active == 0


def test_strict_content_range_validation_rejects_inconsistent_responses():
    assert S.parse_content_range("bytes 10-5/20") is None
    assert S.parse_content_range("bytes 0-20/20") is None
    assert S.parse_content_range("bytes 20-25/20") is None

    total = len(DATA)

    def make_case(name, header_fn):
        def handle(req):
            rng = req.headers.get("Range")
            a, b = rng.split("=")[1].split("-")
            start, end = int(a), (int(b) if b else total - 1)
            cr_value, cl_value, body = header_fn(start, end)
            req.send_response(206)
            req.send_header("Content-Range", cr_value)
            req.send_header("Content-Length", str(cl_value))
            req.end_headers()
            try:
                req.wfile.write(body)
            except (ConnectionError, OSError):
                pass
        return name, handle

    cases = [
        make_case("wrong_start", lambda s, e: (
            f"bytes {s + 1}-{e}/{total}", e - s, DATA[s + 1:e + 1])),
        make_case("inverted_range", lambda s, e: (
            f"bytes {s + 10}-{s}/{total}", 0, b"")),
        make_case("exceeds_requested_end", lambda s, e: (
            f"bytes {s}-{min(total - 1, e + 1)}/{total}",
            min(total - 1, e + 1) - s + 1,
            DATA[s:min(total - 1, e + 1) + 1])),
        make_case("wrong_total", lambda s, e: (
            f"bytes {s}-{e}/{total + 1}", e - s + 1, DATA[s:e + 1])),
        make_case("wildcard_total", lambda s, e: (
            f"bytes {s}-{e}/*", e - s + 1, DATA[s:e + 1])),
        make_case("content_length_mismatch", lambda s, e: (
            f"bytes {s}-{s + 1023}/{total}", 512, DATA[s:s + 512])),
    ]

    with tempfile.TemporaryDirectory() as d:
        for name, handler_fn in cases:
            url, srv = _serve_custom(handler_fn)
            path = os.path.join(d, f"{name}.bin")
            dl = S.SegmentedDownload(url, path, total, connections=4)
            t0 = time.monotonic()
            try:
                dl.run()
            except S.RangeNotSupported:
                elapsed = time.monotonic() - t0
                assert elapsed < 2.0, (name, elapsed)
                assert dl.active == 0, (name, dl.active)
            else:
                raise AssertionError(f"Expected RangeNotSupported for {name}")
            finally:
                srv.shutdown()


def test_premature_eof_on_capped_206_retries_and_fails_when_persistent():
    total = len(DATA)
    cap = 512 * 1024
    trunc = 64 * 1024

    # Subcase A: transient premature EOF on the first capped 206, then recovers.
    state = {"calls": 0}
    lock = threading.Lock()

    def handle_transient(req):
        rng = req.headers.get("Range")
        a, b = rng.split("=")[1].split("-")
        start = int(a)
        req_end = int(b) if b else total - 1
        end = min(req_end, start + cap - 1)
        body = DATA[start:end + 1]
        with lock:
            state["calls"] += 1
            should_truncate = (state["calls"] == 1)
        req.send_response(206)
        req.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        req.send_header("Connection", "close")
        if not should_truncate:
            req.send_header("Content-Length", str(len(body)))
        req.end_headers()
        try:
            req.wfile.write(body[:trunc] if should_truncate else body)
        except (ConnectionError, OSError):
            pass

    with tempfile.TemporaryDirectory() as d:
        url, srv = _serve_custom(handle_transient)
        path = os.path.join(d, "transient_eof.bin")
        dl = S.SegmentedDownload(url, path, total, connections=2)
        try:
            assert dl.run() is True
        finally:
            srv.shutdown()
        assert _read(path) == DATA
        assert not os.path.exists(S.state_path(path))
        assert len(dl.errors) >= 1, "Expected transient premature EOF to be recorded and retried"
        assert dl.active == 0

    # Subcase B: persistent premature EOF on every capped 206 fails without reporting success.
    def handle_persistent(req):
        rng = req.headers.get("Range")
        a, b = rng.split("=")[1].split("-")
        start = int(a)
        req_end = int(b) if b else total - 1
        end = min(req_end, start + cap - 1)
        body = DATA[start:end + 1]
        req.send_response(206)
        req.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        req.send_header("Connection", "close")
        req.end_headers()
        try:
            req.wfile.write(body[:trunc])
        except (ConnectionError, OSError):
            pass

    with tempfile.TemporaryDirectory() as d:
        url, srv = _serve_custom(handle_persistent)
        path = os.path.join(d, "persistent_eof.bin")
        dl = S.SegmentedDownload(url, path, total, connections=2)
        try:
            with patch.object(S, "MAX_WORKER_FAILURES", 2):
                try:
                    dl.run()
                except (ConnectionError, OSError, http.client.HTTPException):
                    pass
                else:
                    raise AssertionError("Expected persistent premature EOF to fail")
        finally:
            srv.shutdown()
        assert os.path.exists(S.state_path(path))
        assert dl.active == 0


class _FaultingFileProxy:
    def __init__(self, inner, on_write):
        self._inner = inner
        self._on_write = on_write

    def write(self, data):
        return self._on_write(self._inner, data)

    def seek(self, *args, **kwargs):
        return self._inner.seek(*args, **kwargs)

    def close(self):
        return self._inner.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return self._inner.__exit__(*exc)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def test_local_filesystem_errors_fail_promptly_without_retries():
    real_open = builtins.open

    # Subcase A: ENOSPC on the second write; checkpoint preserves only committed writes and resumes cleanly.
    with tempfile.TemporaryDirectory() as d:
        url, _, srv = serve()
        path = os.path.join(d, "enospc.bin")
        write_lock = threading.Lock()
        writes = {"count": 0, "committed": 0}

        def on_write(inner, data):
            with write_lock:
                writes["count"] += 1
                if writes["count"] >= 2:
                    raise OSError(errno.ENOSPC, "No space left on device")
                n = inner.write(data)
                writes["committed"] += n
                return n

        def fake_open(file, mode="r", *args, **kwargs):
            fh = real_open(file, mode, *args, **kwargs)
            if file == path and mode == "r+b" and kwargs.get("buffering") == 0:
                return _FaultingFileProxy(fh, on_write)
            return fh

        dl = S.SegmentedDownload(url, path, len(DATA), connections=4)
        t0 = time.monotonic()
        try:
            with patch.object(S, "open", fake_open, create=True):
                try:
                    dl.run()
                except OSError as exc:
                    elapsed = time.monotonic() - t0
                    assert exc.errno == errno.ENOSPC, exc
                    assert elapsed < 2.0, elapsed
                else:
                    raise AssertionError("Expected ENOSPC error")
            assert dl.active == 0
            assert os.path.exists(S.state_path(path))
            with open(S.state_path(path), encoding="utf-8") as f:
                cp = json.load(f)
            saved_bytes = sum(pos - start for start, _, pos in cp["segments"])
            assert saved_bytes == writes["committed"], (saved_bytes, writes["committed"])
            assert saved_bytes > 0 and saved_bytes < len(DATA)

            # Resume without the fault and verify exact output.
            assert S.SegmentedDownload(url, path, len(DATA), connections=4).run() is True
        finally:
            srv.shutdown()
        assert _read(path) == DATA
        assert not os.path.exists(S.state_path(path))

    # Subcase B: short local write fails immediately without retries.
    with tempfile.TemporaryDirectory() as d:
        url, _, srv = serve()
        path = os.path.join(d, "short_write.bin")

        def on_short_write(inner, data):
            return inner.write(data[:max(1, len(data) // 2)])

        def fake_open(file, mode="r", *args, **kwargs):
            fh = real_open(file, mode, *args, **kwargs)
            if file == path and mode == "r+b" and kwargs.get("buffering") == 0:
                return _FaultingFileProxy(fh, on_short_write)
            return fh

        dl = S.SegmentedDownload(url, path, len(DATA), connections=2)
        t0 = time.monotonic()
        try:
            with patch.object(S, "open", fake_open, create=True):
                try:
                    dl.run()
                except IOError as exc:
                    elapsed = time.monotonic() - t0
                    assert "Short file write" in str(exc), exc
                    assert elapsed < 2.0, elapsed
                else:
                    raise AssertionError("Expected short write IOError")
        finally:
            srv.shutdown()
        assert dl.active == 0
        assert os.path.exists(S.state_path(path))


def test_worker_open_failure_accounted_for_and_resumable():
    real_open = builtins.open

    # Subcase A: all worker opens fail with PermissionError.
    with tempfile.TemporaryDirectory() as d:
        url, _, srv = serve()
        path = os.path.join(d, "eacces.bin")

        def fake_open(file, mode="r", *args, **kwargs):
            if file == path and mode == "r+b" and kwargs.get("buffering") == 0:
                raise PermissionError(errno.EACCES, "Permission denied")
            return real_open(file, mode, *args, **kwargs)

        dl = S.SegmentedDownload(url, path, len(DATA), connections=4)
        t0 = time.monotonic()
        try:
            with patch.object(S, "open", fake_open, create=True):
                try:
                    dl.run()
                except PermissionError as exc:
                    elapsed = time.monotonic() - t0
                    assert exc.errno == errno.EACCES, exc
                    assert elapsed < 2.0, elapsed
                else:
                    raise AssertionError("Expected PermissionError")
        finally:
            srv.shutdown()
        assert dl.active == 0
        assert any(isinstance(e, PermissionError) for e in dl.errors)
        assert os.path.exists(S.state_path(path))

    # Subcase B: single worker open fails with EMFILE while siblings run; then resume succeeds.
    with tempfile.TemporaryDirectory() as d:
        url, _, srv = serve(per_conn_rate=2 * 1024 * 1024)
        path = os.path.join(d, "emfile.bin")
        open_lock = threading.Lock()
        opens = {"count": 0}

        def fake_open(file, mode="r", *args, **kwargs):
            if file == path and mode == "r+b" and kwargs.get("buffering") == 0:
                with open_lock:
                    opens["count"] += 1
                    if opens["count"] == 1:
                        raise OSError(errno.EMFILE, "Too many open files")
            return real_open(file, mode, *args, **kwargs)

        dl = S.SegmentedDownload(url, path, len(DATA), connections=4)
        t0 = time.monotonic()
        try:
            with patch.object(S, "open", fake_open, create=True):
                try:
                    dl.run()
                except OSError as exc:
                    elapsed = time.monotonic() - t0
                    assert exc.errno == errno.EMFILE, exc
                    assert elapsed < 2.0, elapsed
                else:
                    raise AssertionError("Expected EMFILE OSError")
            assert dl.active == 0
            assert any(getattr(e, "errno", None) == errno.EMFILE for e in dl.errors)
            assert os.path.exists(S.state_path(path))

            # Resume cleanly without the fault.
            assert S.SegmentedDownload(url, path, len(DATA), connections=4).run() is True
        finally:
            srv.shutdown()
        assert _read(path) == DATA
        assert not os.path.exists(S.state_path(path))


def test_content_range_zero_wildcard_and_boundary_cases():
    import transfer

    # Explicit numeric zero totals must be rejected for satisfied byte ranges.
    for value in ("bytes 0-3/0", "bytes 0-0/0", "bytes 0-0/00", "bytes 1-2/0"):
        assert S.parse_content_range(value) is None, value

    # Wildcard (*) totals stay supported (mapped to total == 0).
    assert S.parse_content_range("bytes 0-0/*") == (0, 0, 0)
    assert S.parse_content_range("bytes 0-3/*") == (0, 3, 0)
    assert S.parse_content_range("bytes 100-199/*") == (100, 199, 0)
    assert S.parse_content_range("bytes 5-4/*") is None

    # Valid boundary conditions.
    assert S.parse_content_range("bytes 0-0/1") == (0, 0, 1)
    assert S.parse_content_range("bytes 0-3/4") == (0, 3, 4)
    assert S.parse_content_range("bytes 3-3/4") == (3, 3, 4)

    # Invalid boundary conditions.
    for value in ("bytes 0-4/4", "bytes 4-4/4", "bytes 4-3/4"):
        assert S.parse_content_range(value) is None, value

    # Shared response_plan must reject explicit zero total and unverified wildcard completion.
    try:
        transfer.response_plan(206, {"content-range": "bytes 0-3/0"}, 0)
    except IOError:
        pass
    else:
        raise AssertionError("transfer.response_plan accepted bytes 0-3/0")
    try:
        transfer.response_plan(206, {"content-range": "bytes 0-3/*"}, 0)
    except IOError:
        pass
    else:
        raise AssertionError("transfer.response_plan accepted unverified wildcard bytes 0-3/*")
    assert transfer.response_plan(206, {"content-range": "bytes 0-3/*"}, 0, expected_total=4) == (0, 4)
    assert transfer.response_plan(206, {"content-range": "bytes 0-3/4"}, 0) == (0, 4)

    # Live HTTP 206 with Content-Range: bytes 0-3/0 must be rejected fast by SegmentedDownload.
    def handle_zero_total(req):
        req.send_response(206)
        req.send_header("Content-Range", "bytes 0-3/0")
        req.send_header("Content-Length", "4")
        req.end_headers()
        try:
            req.wfile.write(DATA[:4])
        except (ConnectionError, OSError):
            pass

    with tempfile.TemporaryDirectory() as d:
        url, srv = _serve_custom(handle_zero_total)
        path = os.path.join(d, "zero_total.bin")
        dl = S.SegmentedDownload(url, path, 4, connections=1)
        t0 = time.monotonic()
        try:
            dl.run()
        except S.RangeNotSupported:
            assert time.monotonic() - t0 < 2.0
            assert dl.active == 0
        else:
            raise AssertionError("Expected RangeNotSupported for bytes 0-3/0")
        finally:
            srv.shutdown()


def test_checkpoint_failure_precedence_and_preservation():
    real_replace = os.replace
    real_open = builtins.open

    # Subcase A: transient ConnectionError followed by final checkpoint ENOSPC.
    # ENOSPC must surface ahead of ConnectionError and preserve the prior valid checkpoint.
    def handle_truncate(req):
        req.send_response(206)
        req.send_header("Content-Range", f"bytes 0-{len(DATA) - 1}/{len(DATA)}")
        req.send_header("Connection", "close")
        req.end_headers()
        try:
            req.wfile.write(DATA[:64 * 1024])
        except (ConnectionError, OSError):
            pass

    with tempfile.TemporaryDirectory() as d:
        url, srv = _serve_custom(handle_truncate)
        path = os.path.join(d, "transient_then_enospc.bin")
        cp_path = S.state_path(path)
        calls = {"replace": 0}
        snapshot = {}

        def fake_replace(src, dst):
            calls["replace"] += 1
            if any(isinstance(e, ConnectionError) for e in dl.errors):
                raise OSError(errno.ENOSPC, "No space left on device")
            real_replace(src, dst)
            with open(cp_path, "rb") as f:
                snapshot["bytes"] = f.read()

        dl = S.SegmentedDownload(url, path, len(DATA), connections=1)
        try:
            with patch.object(S, "MAX_WORKER_FAILURES", 1), \
                    patch.object(S.os, "replace", fake_replace):
                try:
                    dl.run()
                except OSError as exc:
                    assert exc.errno == errno.ENOSPC, exc
                else:
                    raise AssertionError("Expected ENOSPC to take precedence over ConnectionError")
        finally:
            srv.shutdown()
        assert any(isinstance(e, ConnectionError) for e in dl.errors), dl.errors
        assert dl.active == 0
        assert _read(cp_path) == snapshot["bytes"]
        assert sorted(os.listdir(d)) == sorted([os.path.basename(path), os.path.basename(cp_path)])

    # Subcase B: fatal worker error + final checkpoint ENOSPC.
    # Fatal worker root cause must be preserved and prior valid checkpoint kept intact.
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "fatal_then_enospc.bin")
        cp_path = S.state_path(path)
        calls = {"replace": 0}
        snapshot = {}

        def fake_replace(src, dst):
            calls["replace"] += 1
            if calls["replace"] == 1:
                real_replace(src, dst)
                with open(cp_path, "rb") as f:
                    snapshot["bytes"] = f.read()
                return
            raise OSError(errno.ENOSPC, "No space left on device")

        def fake_open(file, mode="r", *args, **kwargs):
            if file == path and mode == "r+b" and kwargs.get("buffering") == 0:
                raise PermissionError(errno.EACCES, "Permission denied")
            return real_open(file, mode, *args, **kwargs)

        dl = S.SegmentedDownload("unused", path, len(DATA), connections=1)
        with patch.object(S, "open", fake_open, create=True), \
                patch.object(S.os, "replace", fake_replace):
            try:
                dl.run()
            except PermissionError as exc:
                assert exc.errno == errno.EACCES, exc
            else:
                raise AssertionError("Expected fatal PermissionError root cause to be preserved")
        assert dl.active == 0
        assert _read(cp_path) == snapshot["bytes"]
        assert sorted(os.listdir(d)) == sorted([os.path.basename(path), os.path.basename(cp_path)])

    # Subcase C: periodic checkpoint ENOSPC must never report completion even if segments finish.
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "periodic_enospc_complete.bin")
        cp_path = S.state_path(path)
        calls = {"replace": 0}
        snapshot = {}
        save_failed = threading.Event()

        def fake_replace(src, dst):
            calls["replace"] += 1
            if calls["replace"] == 1:
                real_replace(src, dst)
                with open(cp_path, "rb") as f:
                    snapshot["bytes"] = f.read()
                return
            save_failed.set()
            raise OSError(errno.ENOSPC, "No space left on device")

        dl = S.SegmentedDownload("unused", path, 64, connections=1)

        def finish_after_save_error(worker):
            save_failed.wait(3.0)
            with open(path, "r+b") as f:
                f.write(b"x" * 64)
            with dl.lock:
                for seg in dl.segments:
                    seg.pos = seg.end
                dl.active -= 1

        dl._worker = finish_after_save_error
        with patch.object(S.os, "replace", fake_replace):
            try:
                dl.run()
            except OSError as exc:
                assert exc.errno == errno.ENOSPC, exc
            else:
                raise AssertionError("Expected periodic checkpoint ENOSPC to fail completion")
        assert dl.active == 0
        assert _read(cp_path) == snapshot["bytes"]
        assert sorted(os.listdir(d)) == sorted([os.path.basename(path), os.path.basename(cp_path)])

    # Subcase D: fatal worker error + all segments complete + should_stop() == True.
    # Must surface the fatal error instead of returning False or calling _finish().
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "fatal_complete_stopped.bin")
        cp_path = S.state_path(path)
        dl = S.SegmentedDownload("unused", path, 64, connections=1, should_stop=lambda: True)

        def complete_with_fatal(worker):
            with open(path, "r+b") as f:
                f.write(b"x" * 64)
            with dl.lock:
                for seg in dl.segments:
                    seg.pos = seg.end
                dl._record_fatal(PermissionError(errno.EACCES, "denied"))
                dl.active -= 1

        dl._worker = complete_with_fatal
        try:
            dl.run()
        except PermissionError as exc:
            assert exc.errno == errno.EACCES, exc
        else:
            raise AssertionError("Expected fatal worker error even when segments completed and stopped")
        assert os.path.exists(cp_path)
        assert dl.active == 0


def test_initial_checkpoint_enospc_leaves_zero_active_and_preserves_checkpoint():
    real_thread_start = threading.Thread.start

    # Subcase A: resuming download with pre-existing valid checkpoint and 4 connections.
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "resume_enospc.bin")
        cp_path = S.state_path(path)
        partial_len = 1 * 1024 * 1024
        with open(path, "wb") as f:
            f.write(DATA[:partial_len])
        with open(cp_path, "w", encoding="utf-8") as f:
            json.dump({"total": len(DATA), "segments": [[0, len(DATA), partial_len]]}, f)
        prior_cp = _read(cp_path)

        dl = S.SegmentedDownload("unused", path, len(DATA), connections=4)
        worker_calls = []
        thread_starts = []
        dl._worker = lambda worker: worker_calls.append(worker)

        def spy_start(self):
            thread_starts.append(self)
            return real_thread_start(self)

        with patch.object(S.os, "replace", side_effect=OSError(errno.ENOSPC, "No space left on device")), \
                patch.object(threading.Thread, "start", spy_start):
            try:
                dl.run()
            except OSError as exc:
                assert exc.errno == errno.ENOSPC, exc
            else:
                raise AssertionError("Expected ENOSPC on initial checkpoint save")

        assert dl.active == 0, dl.active
        assert worker_calls == [], worker_calls
        assert thread_starts == [], thread_starts
        assert _read(cp_path) == prior_cp
        assert sorted(os.listdir(d)) == sorted([os.path.basename(path), os.path.basename(cp_path)])

    # Subcase B: fresh download with 4 connections and no pre-existing checkpoint.
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "fresh_enospc.bin")
        cp_path = S.state_path(path)
        dl = S.SegmentedDownload("unused", path, len(DATA), connections=4)
        worker_calls = []
        thread_starts = []
        dl._worker = lambda worker: worker_calls.append(worker)

        def spy_start(self):
            thread_starts.append(self)
            return real_thread_start(self)

        with patch.object(S.os, "replace", side_effect=OSError(errno.ENOSPC, "No space left on device")), \
                patch.object(threading.Thread, "start", spy_start):
            try:
                dl.run()
            except OSError as exc:
                assert exc.errno == errno.ENOSPC, exc
            else:
                raise AssertionError("Expected ENOSPC on initial checkpoint save")

        assert dl.active == 0, dl.active
        assert worker_calls == [], worker_calls
        assert thread_starts == [], thread_starts
        assert not os.path.exists(cp_path)
        assert os.listdir(d) == [os.path.basename(path)]


def test_uninterrupted_capped_206_swap_aborts_immediately():
    total = len(DATA)
    alt = bytes(b ^ 0xFF for b in DATA)
    cap = 512 * 1024

    for conns in (1, 4):
        state = {"calls": 0}
        lock = threading.Lock()

        def handle(req):
            rng = req.headers.get("Range")
            a, b = rng.split("=")[1].split("-")
            start = int(a)
            req_end = int(b) if b else total - 1
            end = min(req_end, start + cap - 1)
            with lock:
                state["calls"] += 1
                swapped = state["calls"] >= 2
            if swapped:
                # Server replaces representation with same-size different bytes & ETag.
                if req.headers.get("If-Range") == '"v1"':
                    req.send_response(200)
                    req.send_header("ETag", '"v2"')
                    req.send_header("Content-Length", str(total))
                    req.end_headers()
                    try:
                        req.wfile.write(alt[:64 * 1024])
                    except (ConnectionError, OSError):
                        pass
                    return
                payload = alt[start:end + 1]
                etag = '"v2"'
            else:
                payload = DATA[start:end + 1]
                etag = '"v1"'
            req.send_response(206)
            req.send_header("ETag", etag)
            req.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            req.send_header("Content-Length", str(len(payload)))
            req.end_headers()
            try:
                req.wfile.write(payload)
            except (ConnectionError, OSError):
                pass

        with tempfile.TemporaryDirectory() as d:
            url, srv = _serve_custom(handle)
            path = os.path.join(d, f"swap_{conns}.bin")
            dl = S.SegmentedDownload(url, path, total, connections=conns)
            try:
                dl.run()
            except S.RemoteFileChanged:
                pass
            else:
                raise AssertionError(f"Expected RemoteFileChanged for conns={conns}")
            finally:
                srv.shutdown()
            assert dl.active == 0
            assert os.path.exists(S.state_path(path))
            # No byte from `alt` may have been written into the output file.
            raw = _read(path)
            with open(S.state_path(path), encoding="utf-8") as f:
                cp = json.load(f)
            for start, _, pos in cp["segments"]:
                if pos > start:
                    assert raw[start:pos] == DATA[start:pos], (conns, start, pos)


def test_segmented_pause_resume_same_size_etag_swap_fails_closed():
    from remote_validator import RemoteValidator, ValidatorState, source_id, target_id

    total = len(DATA)
    alt = bytes(b ^ 0xAA for b in DATA)
    partial_len = 2 * 1024 * 1024

    for mode in ("200_if_range", "206_new_etag", "206_dropped_etag", "206_weak_etag"):
        seen_if_range = []

        def handle(req):
            seen_if_range.append(req.headers.get("If-Range"))
            rng = req.headers.get("Range")
            a, b = rng.split("=")[1].split("-")
            start, end = int(a), (int(b) if b else total - 1)
            if mode == "200_if_range":
                req.send_response(200)
                req.send_header("ETag", '"v2"')
                req.send_header("Content-Length", str(total))
                req.end_headers()
                try:
                    req.wfile.write(alt[:64 * 1024])
                except (ConnectionError, OSError):
                    pass
                return
            body = alt[start:end + 1]
            req.send_response(206)
            if mode == "206_new_etag":
                req.send_header("ETag", '"v2"')
            elif mode == "206_weak_etag":
                req.send_header("ETag", 'W/"v1"')
            req.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            req.send_header("Content-Length", str(len(body)))
            req.end_headers()
            try:
                req.wfile.write(body)
            except (ConnectionError, OSError):
                pass

        with tempfile.TemporaryDirectory() as d:
            url, srv = _serve_custom(handle)
            path = os.path.join(d, f"{mode}.bin")
            cp_path = S.state_path(path)
            with open(path, "wb") as f:
                f.write(DATA[:partial_len])
            v = RemoteValidator(
                state=ValidatorState.STRONG_ETAG,
                etag='"v1"',
                verified=True,
                source_id=source_id(url),
                target_id=target_id(url),
            )
            with open(cp_path, "w", encoding="utf-8") as f:
                json.dump({
                    "total": total,
                    "segments": [[0, total, partial_len]],
                    "validator": v.to_dict(),
                }, f)
            cp_before = _read(cp_path)
            dl = S.SegmentedDownload(url, path, total, connections=2)
            try:
                dl.run()
            except S.RemoteFileChanged:
                pass
            else:
                raise AssertionError(f"Expected RemoteFileChanged for {mode}")
            finally:
                srv.shutdown()
            assert '"v1"' in seen_if_range, (mode, seen_if_range)
            assert _read(path) == DATA[:partial_len]
            cp_after = json.loads(_read(cp_path))
            assert sum(pos - start for start, _, pos in cp_after["segments"]) == partial_len
            assert cp_after["validator"] == json.loads(cp_before)["validator"]
            assert dl.active == 0


def test_segmented_empty_quoted_etag_and_redirect_target_change():
    total = len(DATA)

    # Empty quoted strong ETag '""' works end-to-end and is sent in If-Range.
    seen_if_range = []

    def handle_empty_etag(req):
        seen_if_range.append(req.headers.get("If-Range"))
        rng = req.headers.get("Range")
        a, b = rng.split("=")[1].split("-")
        start = int(a)
        req_end = int(b) if b else total - 1
        end = min(req_end, start + 2 * 1024 * 1024 - 1)
        body = DATA[start:end + 1]
        req.send_response(206)
        req.send_header("ETag", '""')
        req.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        req.send_header("Content-Length", str(len(body)))
        req.end_headers()
        try:
            req.wfile.write(body)
        except (ConnectionError, OSError):
            pass

    with tempfile.TemporaryDirectory() as d:
        url, srv = _serve_custom(handle_empty_etag)
        path = os.path.join(d, "empty_etag.bin")
        pm = S.probe_metadata(url)
        assert pm.etag == '""'
        seen_if_range.clear()
        dl = S.SegmentedDownload(url, path, total, connections=2, probe_meta=pm)
        try:
            assert dl.run() is True
        finally:
            srv.shutdown()
        assert _read(path) == DATA
        assert seen_if_range and all(val == '""' for val in seen_if_range), seen_if_range

    # Redirect target swap (/latest.bin -> /v1.bin vs /v2.bin) with identical
    # size and identical strong ETag "1" must fail with RemoteFileChanged.
    redirect_state = {"calls": 0}
    lock = threading.Lock()

    class RedirectHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path == "/latest.bin":
                with lock:
                    redirect_state["calls"] += 1
                    dest = "/v1.bin" if redirect_state["calls"] == 1 else "/v2.bin"
                self.send_response(302)
                self.send_header("Location", dest)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            rng = self.headers.get("Range")
            a, b = rng.split("=")[1].split("-")
            start = int(a)
            end = min(int(b) if b else total - 1, start + 512 * 1024 - 1)
            body = DATA[start:end + 1]
            self.send_response(206)
            self.send_header("ETag", '"1"')
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (ConnectionError, OSError):
                pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/latest.bin"
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "redirect_swap.bin")
        dl = S.SegmentedDownload(url, path, total, connections=1)
        try:
            dl.run()
        except S.RemoteFileChanged:
            pass
        else:
            raise AssertionError("Expected RemoteFileChanged on redirect target swap")
        finally:
            srv.shutdown()
        assert dl.active == 0


def test_probe_without_etag_atomic_binding_and_persistence_barrier():
    total = len(DATA)
    alt = bytes(b ^ 0x55 for b in DATA)
    real_replace = os.replace

    # Subcase A: probe omitted ETag; Worker 0 binds "v1", concurrent Worker 1 gets "v2".
    # Zero mismatched bytes may be written to disk.
    arrived = {"count": 0}
    both_arrived = threading.Event()
    lock = threading.Lock()

    def handle_race(req):
        rng = req.headers.get("Range")
        a, b = rng.split("=")[1].split("-")
        start, end = int(a), (int(b) if b else total - 1)
        with lock:
            arrived["count"] += 1
            idx = arrived["count"]
            if idx == 2:
                both_arrived.set()
        both_arrived.wait(2.0)
        etag = '"v1"' if idx == 1 else '"v2"'
        body = (DATA if idx == 1 else alt)[start:end + 1]
        req.send_response(206)
        req.send_header("ETag", etag)
        req.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        req.send_header("Content-Length", str(len(body)))
        req.end_headers()
        try:
            req.wfile.write(body)
        except (ConnectionError, OSError):
            pass

    with tempfile.TemporaryDirectory() as d:
        url, srv = _serve_custom(handle_race)
        path = os.path.join(d, "race.bin")
        dl = S.SegmentedDownload(url, path, total, connections=2)
        try:
            dl.run()
        except S.RemoteFileChanged:
            pass
        else:
            raise AssertionError("Expected RemoteFileChanged on concurrent bind conflict")
        finally:
            srv.shutdown()
        assert dl.active == 0
        raw = _read(path)
        with open(S.state_path(path), encoding="utf-8") as f:
            cp = json.load(f)
        assert cp["validator"]["etag"] in ('"v1"', '"v2"'), cp["validator"]
        bound_payload = DATA if cp["validator"]["etag"] == '"v1"' else alt
        for start, _, pos in cp["segments"]:
            if pos > start:
                assert raw[start:pos] == bound_payload[start:pos], (start, pos)

    # Subcase B: binder _save_state() fails with ENOSPC; waiting sibling wakes up
    # immediately and ZERO bytes are written to self.path by any worker.
    def handle_ok(req):
        rng = req.headers.get("Range")
        a, b = rng.split("=")[1].split("-")
        start, end = int(a), (int(b) if b else total - 1)
        body = DATA[start:end + 1]
        req.send_response(206)
        req.send_header("ETag", '"v1"')
        req.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        req.send_header("Content-Length", str(len(body)))
        req.end_headers()
        try:
            req.wfile.write(body)
        except (ConnectionError, OSError):
            pass

    with tempfile.TemporaryDirectory() as d:
        url, srv = _serve_custom(handle_ok)
        path = os.path.join(d, "barrier_enospc.bin")
        calls = {"replace": 0}
        replace_lock = threading.Lock()

        def fail_second_replace(src, dst):
            with replace_lock:
                calls["replace"] += 1
                n = calls["replace"]
            if n == 1:
                return real_replace(src, dst)
            raise OSError(errno.ENOSPC, "No space left on device")

        dl = S.SegmentedDownload(url, path, total, connections=4)
        t0 = time.monotonic()
        try:
            with patch.object(S.os, "replace", fail_second_replace):
                try:
                    dl.run()
                except OSError as exc:
                    assert exc.errno == errno.ENOSPC, exc
                else:
                    raise AssertionError("Expected ENOSPC from validator persistence barrier")
        finally:
            srv.shutdown()
        assert time.monotonic() - t0 < 2.0
        assert dl.active == 0
        assert os.path.getsize(path) == 0


def test_already_complete_segmented_checkpoint_validates_remote_before_finish():
    from remote_validator import RemoteValidator, ValidatorState, source_id, target_id

    payload = b"A" * 1024
    etag_box = {"etag": '"v1"'}

    def handle(req):
        req.send_response(206)
        req.send_header("ETag", etag_box["etag"])
        req.send_header("Content-Range", f"bytes 0-0/{len(payload)}")
        req.send_header("Content-Length", "1")
        req.end_headers()
        try:
            req.wfile.write(payload[:1])
        except (ConnectionError, OSError):
            pass

    with tempfile.TemporaryDirectory() as d:
        url, srv = _serve_custom(handle)
        path = os.path.join(d, "complete.bin")
        cp_path = S.state_path(path)
        Path_write = open(path, "wb")
        Path_write.write(payload)
        Path_write.close()
        v = RemoteValidator(
            state=ValidatorState.STRONG_ETAG,
            etag='"v1"',
            verified=True,
            source_id=source_id(url),
            target_id=target_id(url),
        )
        with open(cp_path, "w", encoding="utf-8") as f:
            json.dump({
                "total": len(payload),
                "segments": [[0, len(payload), len(payload)]],
                "validator": v.to_dict(),
            }, f)
        try:
            # Direct run() with swapped ETag must refuse _finish() and keep checkpoint.
            etag_box["etag"] = '"v2"'
            try:
                S.SegmentedDownload(url, path, len(payload), connections=2).run()
            except S.RemoteFileChanged:
                pass
            else:
                raise AssertionError("Expected RemoteFileChanged on complete checkpoint swap")
            assert os.path.exists(cp_path)

            # With probe_meta showing swapped ETag, also refuse _finish().
            pm_bad = S.probe_metadata(url)
            try:
                S.SegmentedDownload(url, path, len(payload), connections=2, probe_meta=pm_bad).run()
            except S.RemoteFileChanged:
                pass
            else:
                raise AssertionError("Expected RemoteFileChanged with swapped probe_meta")
            assert os.path.exists(cp_path)

            # Matching ETag succeeds and removes checkpoint.
            etag_box["etag"] = '"v1"'
            assert S.SegmentedDownload(url, path, len(payload), connections=2).run() is True
            assert not os.path.exists(cp_path)
            assert _read(path) == payload
        finally:
            srv.shutdown()


def test_legacy_segmented_checkpoint_not_promoted_to_verified():
    total = len(DATA)
    partial_len = 1 * 1024 * 1024
    etag_box = {"etag": '"v1"'}

    def handle(req):
        rng = req.headers.get("Range")
        a, b = rng.split("=")[1].split("-")
        start = int(a)
        end = min(int(b) if b else total - 1, start + 512 * 1024 - 1)
        body = DATA[start:end + 1]
        req.send_response(206)
        req.send_header("ETag", etag_box["etag"])
        req.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        req.send_header("Content-Length", str(len(body)))
        req.end_headers()
        try:
            if start > partial_len and not stop_flag["now"]:
                stop_flag["now"] = True
                time.sleep(0.4)
            req.wfile.write(body)
        except (ConnectionError, OSError):
            pass

    with tempfile.TemporaryDirectory() as d:
        url, srv = _serve_custom(handle)
        path = os.path.join(d, "legacy.bin")
        cp_path = S.state_path(path)
        with open(path, "wb") as f:
            f.write(DATA[:partial_len])
        with open(cp_path, "w", encoding="utf-8") as f:
            json.dump({"total": total, "segments": [[0, total, partial_len]]}, f)

        # Pause after first chunk: checkpoint must record legacy_tail_only, verified=False.
        stop_flag = {"now": False}
        def on_prog(n):
            if n > partial_len:
                stop_flag["now"] = True

        dl = S.SegmentedDownload(
            url, path, total, connections=1,
            should_stop=lambda: stop_flag["now"], on_progress=on_prog,
        )
        try:
            assert dl.run() is False
            with open(cp_path, encoding="utf-8") as f:
                cp = json.load(f)
            assert cp["validator"]["state"] == "legacy_tail_only"
            assert cp["validator"]["verified"] is False
            assert cp["validator"]["etag"] == '"v1"'

            # Subsequent swap to "v2" must abort with RemoteFileChanged.
            etag_box["etag"] = '"v2"'
            try:
                S.SegmentedDownload(url, path, total, connections=1).run()
            except S.RemoteFileChanged:
                pass
            else:
                raise AssertionError("Expected RemoteFileChanged on legacy tail swap")
        finally:
            srv.shutdown()


def test_segmented_stored_total_conflict_raises_remote_file_changed():
    t10 = 10 * 1024 * 1024
    t12 = 12 * 1024 * 1024
    with tempfile.TemporaryDirectory() as d:
        # Existing checkpoint with total=10 MiB resumed with total=12 MiB.
        path = os.path.join(d, "cp_conflict.bin")
        cp_path = S.state_path(path)
        with open(path, "wb") as f:
            f.write(b"x" * 1024)
        with open(cp_path, "w", encoding="utf-8") as f:
            json.dump({"total": t10, "segments": [[0, t10, 1024]]}, f)
        before = _read(cp_path)
        try:
            S.SegmentedDownload("unused", path, t12).run()
        except S.RemoteFileChanged:
            pass
        else:
            raise AssertionError("Expected RemoteFileChanged on checkpoint total conflict")
        assert _read(cp_path) == before

        # Sequential upgrade with expected_total=10 MiB vs total=12 MiB.
        path2 = os.path.join(d, "upgrade_conflict.bin")
        with open(path2, "wb") as f:
            f.write(b"x" * 1024)
        try:
            S.SegmentedDownload(
                "unused", path2, t12, sequential_partial=True, expected_total=t10
            ).run()
        except S.RemoteFileChanged:
            pass
        else:
            raise AssertionError("Expected RemoteFileChanged on sequential upgrade total conflict")
        assert not os.path.exists(S.state_path(path2))

        # probe_meta total=12 MiB vs self.total=10 MiB.
        path3 = os.path.join(d, "probe_conflict.bin")
        pm = S.ProbeResult(total=t12, accepts_ranges=True, etag='"v1"', raw_etag='"v1"', status=206)
        try:
            S.SegmentedDownload("unused", path3, t10, probe_meta=pm).run()
        except S.RemoteFileChanged:
            pass
        else:
            raise AssertionError("Expected RemoteFileChanged on probe_meta total conflict")


def test_segmented_rejects_missing_file_identity():
    dl = S.SegmentedDownload("https://example.invalid/out.bin", "out.bin", 7)
    dl._output_id = [1, 0]
    # Some filesystems report the same zero inode for every file.
    info = os.stat_result((0o100600, 0, 1, 1, 0, 0, 7, 0, 0, 0))
    with patch.object(S.os, "stat", return_value=info):
        try:
            dl._check_output()
        except S.DestinationChanged:
            pass
        else:
            raise AssertionError("Accepted an output without a usable file identity")


def test_segmented_destination_swap_at_worker_open_and_finish():
    for stage in ("reservation", "worker", "finish"):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, "out.bin")
            other = Path(d, "other")
            other.write_bytes(b"foreign")
            path.touch()
            info = path.stat()
            dl = S.SegmentedDownload(
                "https://example.invalid/out.bin", str(path), 7, connections=1,
                expected_output_id=[info.st_dev, info.st_ino], sequential_partial=True,
            )
            if stage == "reservation":
                other.replace(path)
            real_open = builtins.open

            def swap_on_open(file, mode="r", *args, **kwargs):
                if stage == "worker" and file == str(path) and kwargs.get("buffering") == 0:
                    other.replace(path)
                return real_open(file, mode, *args, **kwargs)

            def write_segment(seg, worker, fh):
                fh.write(b"payload")
                seg.pos = seg.end

            finish = dl._finish

            def swap_on_finish():
                if stage == "finish":
                    other.replace(path)
                return finish()

            with patch.object(S, "open", swap_on_open, create=True), \
                    patch.object(dl, "_fetch", side_effect=write_segment), \
                    patch.object(dl, "_finish", side_effect=swap_on_finish):
                try:
                    dl.run()
                except S.DestinationChanged:
                    pass
                else:
                    raise AssertionError(f"Accepted replacement at {stage}: {path.read_bytes()}")
            assert path.read_bytes() == b"foreign"
            assert Path(S.state_path(str(path))).exists() == (stage != "reservation")
            assert dl.active == 0


def test_checkpoint_output_id_on_resume():
    with tempfile.TemporaryDirectory() as d:
        path = Path(d, "out.bin")
        path.write_bytes(b"a" * 60)
        st = path.stat()
        checkpoint = Path(S.state_path(str(path)))
        base = {"total": 100, "segments": [[0, 100, 50]]}
        owned = dict(base, output_id=[st.st_dev, st.st_ino])

        def download():
            return S.SegmentedDownload("https://example.invalid/out.bin", str(path), 100)

        for record in (base, owned):
            checkpoint.write_text(json.dumps(record))
            dl = download()
            dl._load_state()
            assert dl.segments[0].pos == 50

        other = Path(d, "other.bin")
        other.write_bytes(b"b" * 100)
        real_open = builtins.open

        def swap_before_open(file, mode="r", *args, **kwargs):
            if file == str(path) and mode == "r+b":
                other.replace(path)
            return real_open(file, mode, *args, **kwargs)

        with patch("builtins.open", side_effect=swap_before_open), patch.object(S, "_make_sparse") as sparse:
            try:
                download().run()
            except IOError as exc:
                assert "Invalid download checkpoint" in str(exc)
            else:
                raise AssertionError("Accepted an output replaced after loading")
            sparse.assert_not_called()
        assert not other.exists() and path.read_bytes() == b"b" * 100
        for record in (owned, dict(owned, segments=[[0, 100, 100]]),
                       dict(owned, output_id=None)):
            checkpoint.write_text(json.dumps(record))
            before = checkpoint.read_bytes()
            try:
                download()._load_state()
            except IOError as exc:
                assert "Invalid download checkpoint" in str(exc)
            else:
                raise AssertionError("Accepted offsets for a different output")
            assert checkpoint.read_bytes() == before
            assert path.read_bytes() == b"b" * 100


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)} passed")
