"""Offline unit and integration checks for remote_validator (PS-16)."""
import errno
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_ui_home = tempfile.TemporaryDirectory()
os.environ["HOME"] = os.environ["USERPROFILE"] = _ui_home.name

import remote_validator as rv


def test_sequential_destination_swap_before_write():
    app, win = _make_window()
    win.settings["max_connections"] = 1
    win.settings["auto_retry_errors"] = True
    try:
        for session in (False, True):
            for prefix in (b"", b"abc"):
                with tempfile.TemporaryDirectory() as d:
                    url = "https://example.invalid/file.bin"
                    task = app.DownloadTask(url, d, "swap")
                    os.makedirs(task.save_dir, exist_ok=True)
                    win._reserve(task)
                    path = Path(task.filepath)
                    path.write_bytes(prefix)
                    moved = Path(d, "moved")
                    headers = {"content-length": "3"}
                    if prefix:
                        headers["content-range"] = "bytes 3-5/6"
                    status = 206 if prefix else 200
                    body = Mock(status=status, status_code=status, url=url, headers=headers)
                    body.read.side_effect = [b"def", b""]
                    body.iter_content.return_value = [b"def"]

                    def swap(*args, **kwargs):
                        rv.save_transfer_meta(*args, **kwargs)
                        path.rename(moved)
                        path.write_bytes(b"unrelated")

                    with patch.object(app, "save_transfer_meta", side_effect=swap):
                        if session:
                            head = Mock(status_code=200, url=url,
                                        headers={"content-length": str(len(prefix) + 3)})
                            with patch.object(win, "_session_request", side_effect=[head, body]):
                                win._download_session_file(task, url)
                        else:
                            with patch.object(app.urllib.request, "urlopen", return_value=body):
                                win._download_direct_file(task)
                    assert path.read_bytes() == b"unrelated", (session, prefix, path.read_bytes())
                    assert moved.read_bytes() == prefix
                    assert task.status == "Error" and task.retry_count == 0, task.error_message
    finally:
        win.close()


def test_cli_destination_swap_during_open():
    import contextlib
    import downloader
    import transfer

    with tempfile.TemporaryDirectory() as root, contextlib.chdir(root):
        link = "https://datanodes.to/demo.zip"
        url = "https://cdn.example.invalid/demo.zip"
        Path("links").write_text(link, encoding="utf-8")
        with patch.object(downloader, "TurnstileSolver"):
            manager = downloader.DownloadManager("links")
        manager.solver.get_direct_link.return_value = {"direct_url": url}
        manager.dl_session.get = Mock(return_value=Mock(
            status_code=200, headers={"content-length": "3"}, url=url,
            iter_content=Mock(return_value=[b"abc"]),
        ))
        real_open = os.open
        path = Path("demo.zip")

        def swap_on_open(name, flags, *args, **kwargs):
            if Path(name) == path:
                path.rename("reserved")
                path.write_bytes(b"unrelated")
            return real_open(name, flags, *args, **kwargs)

        with patch.object(os, "open", side_effect=swap_on_open):
            try:
                manager.download_file(link)
            except transfer.DestinationChanged:
                pass
            else:
                raise AssertionError("CLI accepted a replacement destination")
        assert path.read_bytes() == b"unrelated"
        assert Path("reserved").read_bytes() == b""
        assert list(Path(".").glob(".platinumspoon-*.json"))


def test_parse_strong_etag_rfc9110():
    # Valid strong ETags, including empty quoted strong ETag.
    assert rv.parse_strong_etag('""') == '""'
    assert rv.parse_strong_etag('"abc123"') == '"abc123"'
    assert rv.parse_strong_etag(' \t"abc-123"\t ') == '"abc-123"'
    assert rv.parse_strong_etag('"caf\xe9"') == '"caf\xe9"'

    # Weak ETags and malformed values must be rejected.
    for bad in (
        None,
        "",
        'W/"abc"',
        'w/"abc"',
        'W/""',
        "abc",
        '"unterminated',
        'unopened"',
        '"has space"',
        '"has"quote"',
        '"has\nctl"',
        '"has\rctl"',
        '"has\x00nul"',
        '"has\ttab"',
        '"has\x7fdel"',
        '"' + ("a" * rv.MAX_ETAG_LENGTH) + '"',
    ):
        assert rv.parse_strong_etag(bad) is None, repr(bad)


def test_if_range_strong_etag_only():
    assert rv.if_range_value(None) is None
    assert rv.if_range_value(rv.RemoteValidator()) is None

    # Empty quoted strong ETag must still be sent (check is not None, not truthiness).
    empty = rv.RemoteValidator(
        state=rv.ValidatorState.STRONG_ETAG, etag='""', verified=True
    )
    assert rv.if_range_value(empty) == '""'

    # Strong ETag on legacy tail protects subsequent requests.
    legacy = rv.RemoteValidator(
        state=rv.ValidatorState.LEGACY_TAIL_ONLY, etag='"v1"', verified=False
    )
    assert rv.if_range_value(legacy) == '"v1"'

    # Last-Modified must never be sent in If-Range.
    unval = rv.RemoteValidator(
        state=rv.ValidatorState.UNVALIDATED,
        etag=None,
        last_modified="Wed, 21 Oct 2015 07:28:00 GMT",
        verified=False,
    )
    assert rv.if_range_value(unval) is None


def test_resource_identity_queries_and_volatile_rules():
    # Identity-bearing query parameters are preserved on ordinary hosts.
    s1 = rv.source_id("https://example.org/download.php?id=1")
    s2 = rv.source_id("https://example.org/download.php?id=2")
    assert s1 != s2 and s1.startswith("sha256:") and len(s1) == 71

    # Same query order with normalized scheme/host/default-port/fragment matches.
    assert rv.source_id("https://EXAMPLE.ORG:443/dl?a=1&b=2#frag1") == rv.source_id(
        "https://example.org/dl?a=1&b=2#frag2"
    )
    # Repeated parameter ordering and parameter order are identity-bearing (not merged).
    assert rv.target_id("https://example.org/dl?id=1&id=2") != rv.target_id(
        "https://example.org/dl?id=2&id=1"
    )
    assert rv.source_id("https://example.org/dl?id=1&id=2") != rv.source_id(
        "https://example.org/dl?id=2&id=1"
    )
    assert rv.target_id("https://example.org/dl?a=1&b=2") != rv.target_id(
        "https://example.org/dl?b=2&a=1"
    )
    # Valueless vs empty-value and raw encoding (+ vs %20) remain distinct.
    assert rv.target_id("https://example.org/dl?flag") != rv.target_id(
        "https://example.org/dl?flag="
    )
    assert rv.target_id("https://example.org/dl?q=a+b") != rv.target_id(
        "https://example.org/dl?q=a%20b"
    )
    # Ordinary host query params are NOT stripped even if named like signatures.
    assert rv.target_id("https://example.org/file.bin?sig=aaa") != rv.target_id(
        "https://example.org/file.bin?sig=bbb"
    )

    # Documented Azure/GitHub volatile params are stripped on matched host only.
    gh1 = "https://release-assets.githubusercontent.com/repo/app.zip?se=100&sig=AAA"
    gh2 = "https://release-assets.githubusercontent.com/repo/app.zip?se=200&sig=BBB"
    assert rv.target_id(gh1) == rv.target_id(gh2)
    # Different path or origin still produces a different target_id.
    assert rv.target_id(gh1) != rv.target_id(
        "https://release-assets.githubusercontent.com/repo/other.zip?se=100&sig=AAA"
    )
    assert rv.target_id(gh1) != rv.target_id(
        "https://objects.githubusercontent.com/repo/app.zip?se=100&sig=AAA"
    )

    # Documented AWS presigned params are stripped on matched suffix only,
    # while repeated identity-bearing parameter order stays preserved.
    s3_1 = "https://bucket.s3.amazonaws.com/f.bin?X-Amz-Signature=111&X-Amz-Expires=60"
    s3_2 = "https://bucket.s3.amazonaws.com/f.bin?X-Amz-Signature=222&X-Amz-Expires=90"
    assert rv.target_id(s3_1) == rv.target_id(s3_2)
    # Non-volatile query param on S3 remains identity-bearing.
    assert rv.target_id(s3_1) != rv.target_id(s3_1 + "&versionId=2")
    assert rv.target_id(
        "https://bucket.s3.amazonaws.com/f?id=1&X-Amz-Signature=111&id=2"
    ) != rv.target_id(
        "https://bucket.s3.amazonaws.com/f?id=2&X-Amz-Signature=222&id=1"
    )
    assert rv.target_id(
        "https://bucket.s3.amazonaws.com/f?id=1&X-Amz-Signature=111&id=2"
    ) == rv.target_id(
        "https://bucket.s3.amazonaws.com/f?X-Amz-Signature=222&id=1&id=2"
    )

    # Serialized validator contains digests only, never raw URLs or tokens.
    v = rv.bind_or_verify(
        None,
        status=206,
        headers={"ETag": '"v1"'},
        final_url=gh1,
        source_url="https://example.org/download?secret=token123",
    )
    encoded = json.dumps(v.to_dict())
    assert "token123" not in encoded and "AAA" not in encoded and "example.org" not in encoded
    assert rv.RemoteValidator.from_dict(v.to_dict()) == v


def test_bind_or_verify_transitions_and_legacy_non_promotion():
    url = "https://example.org/file.bin"
    # Fresh strong ETag binds verified=True.
    v = rv.bind_or_verify(
        None, status=206, headers={"ETag": '"v1"'}, final_url=url, source_url=url
    )
    assert v.state is rv.ValidatorState.STRONG_ETAG and v.verified is True and v.etag == '"v1"'

    # Matching strong ETag succeeds.
    v2 = rv.bind_or_verify(
        v, status=206, headers={"ETag": '"v1"'}, final_url=url, source_url=url,
        sent_if_range=True, has_local_bytes=True,
    )
    assert v2 == v

    # Different, weakened, or missing ETag fails closed.
    for headers in ({"ETag": '"v2"'}, {"ETag": 'W/"v1"'}, {}):
        try:
            rv.bind_or_verify(
                v, status=206, headers=headers, final_url=url, source_url=url,
                sent_if_range=True, has_local_bytes=True,
            )
        except rv.RemoteFileChanged:
            pass
        else:
            raise AssertionError(f"Expected RemoteFileChanged for {headers}")

    # Origin/path swap with identical strong ETag fails closed.
    try:
        rv.bind_or_verify(
            v, status=206, headers={"ETag": '"v1"'},
            final_url="https://example.org/v2.bin", source_url=url,
        )
    except rv.RemoteFileChanged:
        pass
    else:
        raise AssertionError("Expected RemoteFileChanged on target change")

    # Legacy partial must NEVER be silently promoted to verified=True.
    legacy = rv.bind_or_verify(
        None, status=206, headers={"ETag": '"v1"'}, final_url=url, source_url=url,
        has_local_bytes=True, legacy_partial=True,
    )
    assert legacy.state is rv.ValidatorState.LEGACY_TAIL_ONLY
    assert legacy.verified is False and legacy.etag == '"v1"'
    # Subsequent swap on legacy tail is still caught.
    try:
        rv.bind_or_verify(
            legacy, status=206, headers={"ETag": '"v2"'}, final_url=url, source_url=url,
            sent_if_range=True, has_local_bytes=True,
        )
    except rv.RemoteFileChanged:
        pass
    else:
        raise AssertionError("Expected RemoteFileChanged on legacy tail swap")

    # Unvalidated host detects explicit Last-Modified change or sudden ETag appearance.
    unval = rv.bind_or_verify(
        None, status=206, headers={"Last-Modified": "Mon, 01 Jan 2024 00:00:00 GMT"},
        final_url=url, source_url=url,
    )
    assert unval.state is rv.ValidatorState.UNVALIDATED and unval.verified is False
    for headers in (
        {"Last-Modified": "Tue, 02 Jan 2024 00:00:00 GMT"},
        {"ETag": '"sudden"'},
    ):
        try:
            rv.bind_or_verify(unval, status=206, headers=headers, final_url=url, source_url=url)
        except rv.RemoteFileChanged:
            pass
        else:
            raise AssertionError(f"Expected RemoteFileChanged for {headers}")


def test_foreign_sidecar_during_fsync_is_preserved():
    for existing in (False, True):
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d, "out.bin"))
            meta = Path(rv.meta_path(path))
            owner = [1, 2]
            validator = rv.RemoteValidator()
            if existing:
                rv.save_transfer_meta(path, owner, validator)
            real_fsync = os.fsync
            fired = False

            def racing_fsync(fd):
                nonlocal fired
                real_fsync(fd)
                if not fired:
                    fired = True
                    foreign = Path(d, "other")
                    foreign.write_bytes(b"foreign")
                    foreign.replace(meta)

            with patch.object(rv.os, "fsync", side_effect=racing_fsync):
                try:
                    rv.save_transfer_meta(path, owner, validator)
                except IOError as exc:
                    assert "unowned" in str(exc)
                else:
                    raise AssertionError("Overwrote unrelated metadata")
            assert fired and meta.read_bytes() == b"foreign"
            assert list(Path(d).iterdir()) == [meta]


def test_psmeta_sidecar_atomic_ownership_and_symlink_protection():
    with tempfile.TemporaryDirectory() as d:
        target = Path(d, "file.bin")
        target.write_bytes(b"hello")
        st = os.stat(target)
        owner = [st.st_dev, st.st_ino]
        v = rv.RemoteValidator(
            state=rv.ValidatorState.STRONG_ETAG,
            etag='"v1"',
            verified=True,
            source_id=rv.source_id("https://example.org/file.bin"),
            target_id=rv.target_id("https://example.org/file.bin"),
        )
        rv.save_transfer_meta(str(target), owner, v, total=100)
        loaded, total = rv.load_transfer_meta(str(target), owner)
        assert loaded == v and total == 100

        # ENOSPC during replace preserves prior valid sidecar and leaves no temp file.
        mp = Path(rv.meta_path(str(target)))
        before = mp.read_bytes()
        with patch.object(rv.os, "replace", side_effect=OSError(errno.ENOSPC, "full")):
            try:
                rv.save_transfer_meta(str(target), owner, v, total=200)
            except OSError as exc:
                assert exc.errno == errno.ENOSPC
            else:
                raise AssertionError("Expected ENOSPC")
        assert mp.read_bytes() == before
        assert sorted(p.name for p in Path(d).iterdir()) == ["file.bin", "file.bin.psmeta.json"]

        # Wrong owner cannot load, overwrite, or delete sidecar.
        wrong_owner = [st.st_dev, st.st_ino + 999999]
        try:
            rv.load_transfer_meta(str(target), wrong_owner)
        except IOError:
            pass
        else:
            raise AssertionError("Expected IOError on wrong owner load")
        try:
            rv.save_transfer_meta(str(target), wrong_owner, v, total=50)
        except IOError:
            pass
        else:
            raise AssertionError("Expected IOError on wrong owner overwrite")
        assert rv.remove_owned_meta(str(target), wrong_owner) is False
        assert mp.exists()

        # Copied sidecar (different inode) fails ownership checks.
        copied = Path(d, "copied.json")
        copied.write_bytes(mp.read_bytes())
        copied.replace(mp)
        assert rv.remove_owned_meta(str(target), owner) is False
        try:
            rv.load_transfer_meta(str(target), owner)
        except IOError:
            pass
        else:
            raise AssertionError("Expected IOError on copied sidecar")
        mp.unlink()

        # Symlink at sidecar path is rejected by load, save, and remove.
        real = Path(d, "other.json")
        real.write_bytes(b"precious")
        try:
            mp.symlink_to(real)
        except OSError:
            pass
        else:
            try:
                rv.load_transfer_meta(str(target), owner)
            except IOError:
                pass
            else:
                raise AssertionError("Expected IOError on symlink load")
            try:
                rv.save_transfer_meta(str(target), owner, v, total=10)
            except IOError:
                pass
            else:
                raise AssertionError("Expected IOError on symlink save")
            assert rv.remove_owned_meta(str(target), owner) is False
            assert real.read_bytes() == b"precious"
            mp.unlink()

        # Owned sidecar removes cleanly.
        rv.save_transfer_meta(str(target), owner, v, total=100)
        assert rv.remove_owned_meta(str(target), owner) is True
        assert not mp.exists()


_qt = None


def _make_window():
    global _qt
    import platinumspoon as app
    _qt = app.QApplication.instance() or app.QApplication([])
    win = app.MainWindow()
    win.manager_timer.stop()
    win.timer.stop()
    win.sched_timer.stop()
    return app, win


def _serve_handler(handler_cls):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}", srv


def test_wildcard_content_range_rejected_as_completion():
    import transfer

    # Unit check: unverified wildcard 206 rejected; verified expected_total accepted.
    try:
        transfer.response_plan(206, {"content-range": "bytes 0-3/*"}, 0)
    except IOError:
        pass
    else:
        raise AssertionError("Expected wildcard Content-Range rejection")
    try:
        transfer.session_response_plan(206, {"content-range": "bytes 100-199/*"}, 100)
    except IOError:
        pass
    else:
        raise AssertionError("Expected wildcard session Content-Range rejection")
    assert transfer.response_plan(206, {"content-range": "bytes 0-3/*"}, 0, expected_total=4) == (0, 4)

    # Mismatched Content-Length against Content-Range rejected too.
    try:
        transfer.response_plan(206, {"content-range": "bytes 0-3/4", "content-length": "2"}, 0)
    except IOError:
        pass
    else:
        raise AssertionError("Expected Content-Length mismatch rejection")

    # End-to-end direct download refuses wildcard 206 completion.
    class WildcardHandler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(206)
            self.send_header("Content-Range", "bytes 0-3/*")
            self.send_header("Content-Length", "4")
            self.end_headers()
            self.wfile.write(b"abcd")

    base, srv = _serve_handler(WildcardHandler)
    app, win = _make_window()
    win.settings["max_connections"] = 1
    win.settings["auto_retry_errors"] = False
    try:
        with tempfile.TemporaryDirectory() as d:
            task = app.DownloadTask(f"{base}/wild.bin", d, "wild")
            win._download_direct_file(task)
            assert task.status == "Error", task.status
            assert "wildcard" in task.error_message.lower(), task.error_message
    finally:
        srv.shutdown()
        win.close()


def test_direct_same_size_etag_swap_durable_sidecar_and_force_redownload():
    # Use > 64 KiB chunks so the first read writes 65536 bytes and pauses cleanly.
    payload_v1 = b"A" * (128 * 1024)
    payload_v2 = b"B" * (128 * 1024)
    state = {"etag": '"v1"', "data": payload_v1, "mode": "ok", "seen_if_range": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            ir = self.headers.get("If-Range")
            state["seen_if_range"].append(ir)
            rng = self.headers.get("Range")
            data = state["data"]
            if rng and state["mode"] == "200_if_range":
                self.send_response(200)
                self.send_header("ETag", state["etag"])
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data[:64])
                except (ConnectionError, OSError):
                    pass
                return
            if rng:
                start = int(rng.split("=")[1].split("-")[0])
                body = data[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
            else:
                body = data
                self.send_response(200)
            self.send_header("ETag", state["etag"])
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (ConnectionError, OSError):
                pass

    base, srv = _serve_handler(Handler)
    app, win = _make_window()
    win.settings["max_connections"] = 1
    win.settings["auto_retry_errors"] = True

    baseline_keys = {
        "uid", "output_id", "segmented", "added_at", "link", "base_save_dir",
        "folder_name", "status", "error_message", "downloaded_bytes",
        "total_bytes", "progress", "is_update", "update_version",
        "install_handled", "filename",
    }

    try:
        with tempfile.TemporaryDirectory() as d:
            # Real _download_direct_file pauses right after chunk 1 WITHOUT pumping
            # Qt's 500ms trigger_history_save timer, proving .psmeta.json is durable.
            url = f"{base}/file.bin?id=42"
            task = app.DownloadTask(url, d, "direct")
            real_consume = win.limiter.consume
            def pause_after_first_chunk(n):
                real_consume(n)
                task.pause_flag = True

            with patch.object(win.limiter, "consume", side_effect=pause_after_first_chunk):
                win._download_direct_file(task)
            assert task.status == "Paused", task.status
            partial_bytes = Path(task.filepath).read_bytes()
            assert 0 < len(partial_bytes) < len(payload_v1)
            assert partial_bytes == payload_v1[:len(partial_bytes)]
            mp = Path(rv.meta_path(task.filepath))
            assert mp.exists(), "Expected synchronous .psmeta.json sidecar before returning Paused"
            meta_data = json.loads(mp.read_text(encoding="utf-8"))
            assert meta_data["validator"]["etag"] == '"v1"'
            assert meta_data["validator"]["verified"] is True
            assert "file.bin" not in json.dumps(meta_data)
            assert set(task.to_dict()) == baseline_keys

            # Simulate server replacing file with same-size different bytes & ETag.
            state["etag"] = '"v2"'
            state["data"] = payload_v2
            task.pause_flag = False

            for mode in ("200_if_range", "206_ignore_if_range"):
                state["mode"] = mode
                state["seen_if_range"].clear()
                win._download_direct_file(task)
                assert state["seen_if_range"] == ['"v1"'], (mode, state["seen_if_range"])
                assert task.status == "Error", (mode, task.status)
                assert task.retry_count == 0, "RemoteFileChanged must never auto-retry"
                # Partial file and sidecar are preserved untruncated.
                assert Path(task.filepath).read_bytes() == partial_bytes
                assert mp.exists()

            # Force Redownload removes owned file + owned sidecar and completes cleanly on v2.
            state["mode"] = "ok"
            win.tasks.append(task)
            win.get_selected_tasks = lambda: [task]
            with patch.object(app.QMessageBox, "warning", return_value=app.QMessageBox.StandardButton.Yes):
                win.force_redownload_selected()
            assert task.status == "Pending"
            assert not mp.exists()
            win._download_direct_file(task)
            assert task.status == "Completed", task.error_message
            assert Path(task.filepath).read_bytes() == payload_v2
            assert not mp.exists()
    finally:
        srv.shutdown()
        win.close()


def test_direct_416_same_size_completion_validates_etag():
    payload = b"Z" * 1024
    state = {"etag": '"v2"', "omit_416_etag": False}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            rng = self.headers.get("Range")
            if rng == "bytes=0-0":
                self.send_response(206)
                self.send_header("ETag", state["etag"])
                self.send_header("Content-Range", f"bytes 0-0/{len(payload)}")
                self.send_header("Content-Length", "1")
                self.end_headers()
                self.wfile.write(payload[:1])
                return
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{len(payload)}")
            if not state["omit_416_etag"]:
                self.send_header("ETag", state["etag"])
            self.send_header("Content-Length", "0")
            self.end_headers()

    base, srv = _serve_handler(Handler)
    app, win = _make_window()
    win.settings["max_connections"] = 1
    win.settings["auto_retry_errors"] = True
    try:
        with tempfile.TemporaryDirectory() as d:
            url = f"{base}/done.bin"
            task = app.DownloadTask(url, d, "done")
            os.makedirs(task.save_dir, exist_ok=True)
            win._reserve(task)
            Path(task.filepath).write_bytes(payload)
            st = os.stat(task.filepath)
            v1 = rv.RemoteValidator(
                state=rv.ValidatorState.STRONG_ETAG,
                etag='"v1"',
                verified=True,
                source_id=rv.source_id(url),
                target_id=rv.target_id(url),
            )
            rv.save_transfer_meta(task.filepath, [st.st_dev, st.st_ino], v1, total=len(payload))

            for omit in (False, True):
                state["omit_416_etag"] = omit
                state["etag"] = '"v2"'
                win._download_direct_file(task)
                assert task.status == "Error" and task.retry_count == 0
                assert Path(rv.meta_path(task.filepath)).exists()

            state["etag"] = '"v1"'
            state["omit_416_etag"] = True
            win._download_direct_file(task)
            assert task.status == "Completed", task.error_message
            assert not Path(rv.meta_path(task.filepath)).exists()
    finally:
        srv.shutdown()
        win.close()


def test_session_same_size_etag_swap_head_shortcut_and_reresolved_origin_path():
    payload_v1 = b"1" * 4096
    payload_v2 = b"2" * 4096
    app, win = _make_window()
    win.settings["auto_retry_errors"] = True
    try:
        with tempfile.TemporaryDirectory() as d:
            link = "https://datanodes.to/abc/file.bin"
            task = app.DownloadTask(link, d, "session")
            os.makedirs(task.save_dir, exist_ok=True)
            win._reserve(task)
            Path(task.filepath).write_bytes(payload_v1)
            st = os.stat(task.filepath)
            dl_url = "https://cdn.example.invalid/files/v1.bin"
            v1 = rv.RemoteValidator(
                state=rv.ValidatorState.STRONG_ETAG,
                etag='"v1"',
                verified=True,
                source_id=rv.source_id(link),
                target_id=rv.target_id(dl_url),
            )
            rv.save_transfer_meta(task.filepath, [st.st_dev, st.st_ino], v1, total=len(payload_v1))

            # HEAD fast-complete trap with same size and different ETag must fail closed.
            def fake_head_swap(method, url, **kw):
                assert method == "HEAD"
                return Mock(
                    status_code=200,
                    headers={"content-length": str(len(payload_v2)), "ETag": '"v2"'},
                    url=dl_url,
                    close=lambda: None,
                )

            with patch.object(win, "_session_request", side_effect=fake_head_swap):
                win._download_session_file(task, dl_url)
            assert task.status == "Error" and task.retry_count == 0
            assert Path(rv.meta_path(task.filepath)).exists()

            # Re-resolved URL changing origin/path with matching ETag "v1" must fail closed.
            other_url = "https://cdn2.example.invalid/files/v1.bin"
            def fake_head_reresolved(method, url, **kw):
                return Mock(
                    status_code=200,
                    headers={"content-length": str(len(payload_v1)), "ETag": '"v1"'},
                    url=other_url,
                    close=lambda: None,
                )

            with patch.object(win, "_session_request", side_effect=fake_head_reresolved):
                win._download_session_file(task, other_url)
            assert task.status == "Error" and task.retry_count == 0
            assert Path(rv.meta_path(task.filepath)).exists()

            # Same origin/path + matching ETag succeeds and removes sidecar.
            def fake_head_ok(method, url, **kw):
                return Mock(
                    status_code=200,
                    headers={"content-length": str(len(payload_v1)), "ETag": '"v1"'},
                    url=dl_url,
                    close=lambda: None,
                )

            with patch.object(win, "_session_request", side_effect=fake_head_ok):
                win._download_session_file(task, dl_url)
            assert task.status == "Completed", task.error_message
            assert not Path(rv.meta_path(task.filepath)).exists()
    finally:
        win.close()


def test_cli_same_size_etag_swap_and_416_validation():
    import downloader
    import transfer

    cwd = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as root:
            os.chdir(root)
            link = "https://datanodes.to/demo.zip"
            Path("links").write_text(link, encoding="utf-8")
            Path("demo.zip").write_bytes(b"abc")
            marker = Path(".platinumspoon-" + downloader.hashlib.sha256(link.encode()).hexdigest() + ".json")
            v1 = rv.RemoteValidator(
                state=rv.ValidatorState.STRONG_ETAG,
                etag='"v1"',
                verified=True,
                source_id=rv.source_id(link),
                target_id=rv.target_id("https://cdn.example.invalid/demo.zip"),
            )
            marker.write_text(json.dumps({
                "filename": "demo.zip",
                "output_id": transfer.file_identity("demo.zip"),
                "total": 6,
                "validator": v1.to_dict(),
            }), encoding="utf-8")

            with patch.object(downloader, "TurnstileSolver"):
                manager = downloader.DownloadManager("links")
            manager.solver.get_direct_link.return_value = {
                "direct_url": "https://cdn.example.invalid/demo.zip"
            }

            def reply(status, headers, data=b""):
                return Mock(
                    status_code=status,
                    headers=headers,
                    url="https://cdn.example.invalid/demo.zip",
                    iter_content=Mock(return_value=[data] if data else []),
                    close=lambda: None,
                )

            # 200 (If-Range mismatch) and 206 (changed ETag) at offset 3 fail closed.
            manager.dl_session.get = Mock(side_effect=[
                reply(200, {"content-length": "6", "ETag": '"v2"'}, b"XXXXXX"),
                reply(206, {"content-range": "bytes 3-5/6", "ETag": '"v2"'}, b"XYZ"),
                reply(206, {"content-range": "bytes 3-5/6", "ETag": '"v1"'}, b"def"),
            ])
            for _ in range(2):
                try:
                    manager.download_file(link)
                except rv.RemoteFileChanged:
                    pass
                else:
                    raise AssertionError("Expected RemoteFileChanged in CLI")
                assert Path("demo.zip").read_bytes() == b"abc"
                assert marker.exists()

            # Matching ETag resumes and completes byte-for-byte.
            assert manager.download_file(link) is True
            assert Path("demo.zip").read_bytes() == b"abcdef"
            assert not marker.exists()

            # 416 same-size completion trap (offset == 6) validates ETag (including omitted ETag).
            marker.write_text(json.dumps({
                "filename": "demo.zip",
                "output_id": transfer.file_identity("demo.zip"),
                "total": 6,
                "validator": v1.to_dict(),
            }), encoding="utf-8")
            manager.dl_session.get = Mock(side_effect=[
                reply(416, {"content-range": "bytes */6", "ETag": '"v2"'}),
                reply(416, {"content-range": "bytes */6"}),
                reply(206, {"content-range": "bytes 0-0/6", "ETag": '"v2"'}, b"X"),
                reply(416, {"content-range": "bytes */6"}),
                reply(206, {"content-range": "bytes 0-0/6", "ETag": '"v1"'}, b"a"),
            ])
            for _ in range(2):
                try:
                    manager.download_file(link)
                except rv.RemoteFileChanged:
                    pass
                else:
                    raise AssertionError("Expected RemoteFileChanged on CLI 416")
                assert marker.exists()
            assert manager.download_file(link) is True
            assert not marker.exists()
            # A full response with the matching validator can replace a
            # known-size partial only after all bytes have arrived.
            partial = Path("demo.zip")
            partial.write_bytes(b"abc")
            marker.write_text(json.dumps({
                "filename": partial.name, "output_id": transfer.file_identity(str(partial)),
                "total": 6, "validator": v1.to_dict(),
            }), encoding="utf-8")
            manager.dl_session.get = Mock(return_value=reply(
                200, {"content-length": "6", "ETag": '"v1"'}, b"abcdef"))
            assert manager.download_file(link) is True
            assert partial.read_bytes() == b"abcdef" and not marker.exists()
            manager.dl_session.close()
    finally:
        os.chdir(cwd)


def test_psmeta_collision_and_removal_plan_ownership():
    import transfer

    app, win = _make_window()
    try:
        with tempfile.TemporaryDirectory() as d:
            # Filename ending in .psmeta.json gets .download suffix.
            t_name = app.DownloadTask("https://example.org/evil.psmeta.json", d, "col")
            os.makedirs(t_name.save_dir, exist_ok=True)
            transfer.reserve_destination(t_name)
            assert t_name.filename.endswith(".download")

            # Candidate with existing foreign .psmeta.json is skipped.
            foreign = Path(t_name.save_dir, "item.zip.psmeta.json")
            foreign.write_bytes(b"foreign")
            t_skip = app.DownloadTask("https://example.org/item.zip", d, "col")
            transfer.reserve_destination(t_skip)
            assert t_skip.filename == "item (1).zip"
            assert foreign.read_bytes() == b"foreign"

            # Owned .psmeta.json is included in RemovalPlan and removed safely.
            v = rv.RemoteValidator(state=rv.ValidatorState.STRONG_ETAG, etag='"v1"', verified=True)
            rv.save_transfer_meta(t_skip.filepath, t_skip.output_id, v, total=10)
            plan = transfer.removal_plan(t_skip)
            assert plan.owns_meta is True
            assert rv.meta_path(t_skip.filepath) in [p for p, _ in plan.targets]
            plan.remove(t_skip)
            assert not Path(t_skip.filepath).exists()
            assert not Path(rv.meta_path(t_skip.filepath)).exists()
            assert foreign.exists()
    finally:
        win.close()


def test_legacy_desktop_and_cli_partials_compatible_without_promotion():
    payload = b"L" * 4096
    state = {"etag": '"v1"'}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            rng = self.headers.get("Range")
            start = int(rng.split("=")[1].split("-")[0]) if rng else 0
            body = payload[start:]
            self.send_response(206 if rng else 200)
            if rng:
                self.send_header("Content-Range", f"bytes {start}-{len(payload) - 1}/{len(payload)}")
            self.send_header("ETag", state["etag"])
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    base, srv = _serve_handler(Handler)
    app, win = _make_window()
    win.settings["max_connections"] = 1
    try:
        with tempfile.TemporaryDirectory() as d:
            url = f"{base}/legacy.bin"
            task = app.DownloadTask(url, d, "legacy")
            os.makedirs(task.save_dir, exist_ok=True)
            win._reserve(task)
            Path(task.filepath).write_bytes(payload[:2048])
            # Capture the validator written during legacy resume (before deletion on finish).
            saved = []
            real_save = rv.save_transfer_meta
            def spy_save(path, oid, val, total=0):
                saved.append(val)
                return real_save(path, oid, val, total=total)

            with patch.object(app, "save_transfer_meta", spy_save):
                win._download_direct_file(task)
            assert task.status == "Completed", task.error_message
            assert len(saved) == 1
            assert saved[0].state is rv.ValidatorState.LEGACY_TAIL_ONLY
            assert saved[0].verified is False
            assert saved[0].etag == '"v1"'
            assert Path(task.filepath).read_bytes() == payload
    finally:
        srv.shutdown()
        win.close()


def test_no_urls_tokens_or_cookies_persisted():
    import downloader
    import segmented
    import transfer

    secret_token = "SYNTHETIC_SECRET_TOKEN_XYZ"
    secret_cookie = "SYNTHETIC_COOKIE_ABC"
    resolved_url = f"https://cdn.example.invalid/secret-path/file.bin?token={secret_token}"
    link = "https://datanodes.to/demo/file.bin"

    app, win = _make_window()
    try:
        with tempfile.TemporaryDirectory() as d:
            task = app.DownloadTask(link, d, "hygiene")
            task._dl_url = resolved_url
            task._dl_cookies = {"session": secret_cookie}
            os.makedirs(task.save_dir, exist_ok=True)
            win._reserve(task)

            v = rv.bind_or_verify(
                None, status=206, headers={"ETag": '"v1"'},
                final_url=resolved_url, source_url=link,
            )
            # Desktop .psmeta.json sidecar
            rv.save_transfer_meta(task.filepath, task.output_id, v, total=100)
            sidecar_text = Path(rv.meta_path(task.filepath)).read_text(encoding="utf-8")
            for forbidden in (secret_token, secret_cookie, "cdn.example.invalid", "secret-path", "datanodes.to"):
                assert forbidden not in sidecar_text, forbidden

            # DownloadTask history dict
            hist_text = json.dumps(task.to_dict())
            for forbidden in (secret_token, secret_cookie, "cdn.example.invalid", "secret-path"):
                assert forbidden not in hist_text, forbidden

            # Segmented .segments.json checkpoint
            seg_path = str(Path(d, "seg.bin"))
            dl = segmented.SegmentedDownload(
                resolved_url, seg_path, 128, validator=v, source_url=link
            )
            dl._load_state()
            with open(seg_path, "wb") as f:
                st = os.fstat(f.fileno())
                dl._output_id = [st.st_dev, st.st_ino]
            dl._save_state()
            cp_text = Path(segmented.state_path(seg_path)).read_text(encoding="utf-8")
            for forbidden in (secret_token, secret_cookie, "cdn.example.invalid", "secret-path", "datanodes.to"):
                assert forbidden not in cp_text, forbidden

            # CLI marker written by downloader.py
            cwd = os.getcwd()
            os.chdir(d)
            try:
                Path("links").write_text(link, encoding="utf-8")
                marker = Path(".platinumspoon-" + downloader.hashlib.sha256(link.encode()).hexdigest() + ".json")
                with patch.object(downloader, "TurnstileSolver"):
                    manager = downloader.DownloadManager("links")
                manager.solver.get_direct_link.return_value = {
                    "direct_url": resolved_url,
                    "cookies": {"session": secret_cookie},
                }
                manager.dl_session.get = Mock(return_value=Mock(
                    status_code=200,
                    headers={"content-length": "10", "ETag": '"v1"'},
                    url=resolved_url,
                    iter_content=Mock(return_value=[b"01234"]),
                    close=lambda: None,
                ))
                try:
                    manager.download_file(link)
                except IOError:
                    pass
                marker_text = marker.read_text(encoding="utf-8")
                for forbidden in (secret_token, secret_cookie, "cdn.example.invalid", "secret-path", "datanodes.to"):
                    assert forbidden not in marker_text, forbidden
                manager.dl_session.close()
            finally:
                os.chdir(cwd)
    finally:
        win.close()


def test_identical_strong_etag_across_distinct_query_resources_fails():
    # Unit-level: identical strong ETag across distinct query-ordered resources fails.
    base_url = "https://example.org/alias"
    u1 = "https://example.org/item?id=1&id=2"
    u2 = "https://example.org/item?id=2&id=1"
    u3 = "https://example.org/item?id=1"
    u4 = "https://example.org/item?id=2"
    for first, second in ((u1, u2), (u3, u4)):
        bound = rv.bind_or_verify(
            None, status=206, headers={"ETag": '"same"'},
            final_url=first, source_url=base_url,
        )
        try:
            rv.bind_or_verify(
                bound, status=206, headers={"ETag": '"same"'},
                final_url=second, source_url=base_url,
                sent_if_range=True, has_local_bytes=True,
            )
        except rv.RemoteFileChanged:
            pass
        else:
            raise AssertionError(f"Expected RemoteFileChanged for {first} vs {second}")

    # End-to-end direct download redirect swap between ?id=1&id=2 and ?id=2&id=1
    # with identical strong ETag and identical byte length.
    data1 = b"1" * (128 * 1024)
    data2 = b"2" * (128 * 1024)
    state = {"target": "/item?id=1&id=2"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path == "/alias":
                self.send_response(302)
                self.send_header("Location", state["target"])
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            data = data1 if self.path == "/item?id=1&id=2" else data2
            rng = self.headers.get("Range")
            if rng:
                start = int(rng.split("=")[1].split("-")[0])
                body = data[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
            else:
                body = data
                self.send_response(200)
            self.send_header("ETag", '"same"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (ConnectionError, OSError):
                pass

    base, srv = _serve_handler(Handler)
    app, win = _make_window()
    win.settings["max_connections"] = 1
    win.settings["auto_retry_errors"] = True
    try:
        with tempfile.TemporaryDirectory() as d:
            task = app.DownloadTask(f"{base}/alias", d, "qswap")
            real_consume = win.limiter.consume
            def pause_once(n):
                real_consume(n)
                task.pause_flag = True

            with patch.object(win.limiter, "consume", side_effect=pause_once):
                win._download_direct_file(task)
            assert task.status == "Paused", task.status
            partial = Path(task.filepath).read_bytes()
            mp = Path(rv.meta_path(task.filepath))
            assert partial == data1[:len(partial)] and mp.exists()

            state["target"] = "/item?id=2&id=1"
            task.pause_flag = False
            win._download_direct_file(task)
            assert task.status == "Error", task.status
            assert task.retry_count == 0
            assert Path(task.filepath).read_bytes() == partial
            assert mp.exists()
    finally:
        srv.shutdown()
        win.close()


def test_stored_total_consistency_across_response_plan_direct_session_cli_and_upgrade():
    import downloader
    import segmented
    import transfer

    # Exact Codex reproducer: 206 with total 8 must be rejected when expected_total=10.
    try:
        transfer.response_plan(
            206, {"Content-Range": "bytes 4-7/8", "Content-Length": "4"}, 4, expected_total=10
        )
    except rv.RemoteFileChanged:
        pass
    else:
        raise AssertionError("Expected RemoteFileChanged for conflicting 206 total")

    # Conflicting 200 Content-Length must also be rejected.
    try:
        transfer.response_plan(200, {"Content-Length": "8"}, 4, expected_total=10)
    except rv.RemoteFileChanged:
        pass
    else:
        raise AssertionError("Expected RemoteFileChanged for conflicting 200 Content-Length")

    # Unverified wildcard must be rejected even when expected_total matches end + 1.
    try:
        transfer.response_plan(
            206, {"Content-Range": "bytes 4-7/*"}, 4, expected_total=8, allow_wildcard=False
        )
    except IOError:
        pass
    else:
        raise AssertionError("Expected IOError for unverified wildcard with allow_wildcard=False")

    # Direct path: partial 4 bytes with stored total=10 rejects 206/8, 200/8, and 416/*/4.
    mode_box = {"mode": "206_8", "etag": None}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            mode = mode_box["mode"]
            if mode == "206_8":
                self.send_response(206)
                self.send_header("Content-Range", "bytes 4-7/8")
                self.send_header("Content-Length", "4")
                if mode_box["etag"]:
                    self.send_header("ETag", mode_box["etag"])
                self.end_headers()
                self.wfile.write(b"wxyz")
            elif mode == "200_8":
                self.send_response(200)
                self.send_header("Content-Length", "8")
                if mode_box["etag"]:
                    self.send_header("ETag", mode_box["etag"])
                self.end_headers()
                self.wfile.write(b"01234567")
            elif mode == "416_4":
                self.send_response(416)
                self.send_header("Content-Range", "bytes */4")
                self.send_header("Content-Length", "0")
                if mode_box["etag"]:
                    self.send_header("ETag", mode_box["etag"])
                self.end_headers()
            elif mode == "206_probe_12":
                self.send_response(206)
                self.send_header("Content-Range", f"bytes 0-0/{12 * 1024 * 1024}")
                self.send_header("Content-Length", "1")
                self.end_headers()
                self.wfile.write(b"x")

    base, srv = _serve_handler(Handler)
    app, win = _make_window()
    win.settings["auto_retry_errors"] = True
    try:
        # Direct checks for both UNVALIDATED and STRONG_ETAG.
        win.settings["max_connections"] = 1
        for state_enum, etag_val in (
            (rv.ValidatorState.UNVALIDATED, None),
            (rv.ValidatorState.STRONG_ETAG, '"v1"'),
        ):
            with tempfile.TemporaryDirectory() as d:
                url = f"{base}/file.bin"
                task = app.DownloadTask(url, d, "direct_total")
                os.makedirs(task.save_dir, exist_ok=True)
                win._reserve(task)
                Path(task.filepath).write_bytes(b"abcd")
                task.downloaded_bytes = 4
                v = rv.RemoteValidator(
                    state=state_enum, etag=etag_val,
                    verified=(etag_val is not None),
                    source_id=rv.source_id(url), target_id=rv.target_id(url),
                )
                rv.save_transfer_meta(task.filepath, task.output_id, v, total=10)
                mode_box["etag"] = etag_val
                for m in ("206_8", "200_8", "416_4"):
                    mode_box["mode"] = m
                    win._download_direct_file(task)
                    assert task.status == "Error", (state_enum, m, task.status)
                    assert task.retry_count == 0, (state_enum, m, task.retry_count)
                    assert Path(task.filepath).read_bytes() == b"abcd"
                    assert Path(rv.meta_path(task.filepath)).exists()

        # Segmented upgrade check: sequential .psmeta.json total=10 MiB vs probe 12 MiB.
        win.settings["max_connections"] = 4
        with tempfile.TemporaryDirectory() as d:
            url = f"{base}/upgrade.bin"
            task = app.DownloadTask(url, d, "upgrade")
            os.makedirs(task.save_dir, exist_ok=True)
            win._reserve(task)
            Path(task.filepath).write_bytes(b"abcd")
            v = rv.RemoteValidator(
                state=rv.ValidatorState.UNVALIDATED, verified=False,
                source_id=rv.source_id(url), target_id=rv.target_id(url),
            )
            rv.save_transfer_meta(task.filepath, task.output_id, v, total=10 * 1024 * 1024)
            mode_box["mode"] = "206_probe_12"
            mode_box["etag"] = None
            win._download_direct_file(task)
            assert task.status == "Error", task.status
            assert task.retry_count == 0
            assert task.segmented is False
            assert not Path(segmented.state_path(task.filepath)).exists()
            assert Path(rv.meta_path(task.filepath)).exists()
            assert Path(task.filepath).read_bytes() == b"abcd"

        # Session path: HEAD shortcut (4), HEAD (8), GET 206/8, GET 416/4 all fail closed.
        with tempfile.TemporaryDirectory() as d:
            link = "https://datanodes.to/abc/s.bin"
            dl_url = "https://cdn.example.invalid/s.bin"
            task = app.DownloadTask(link, d, "session_total")
            os.makedirs(task.save_dir, exist_ok=True)
            win._reserve(task)
            Path(task.filepath).write_bytes(b"abcd")
            v = rv.RemoteValidator(
                state=rv.ValidatorState.UNVALIDATED, verified=False,
                source_id=rv.source_id(link), target_id=rv.target_id(dl_url),
            )
            rv.save_transfer_meta(task.filepath, task.output_id, v, total=10)
            cases = [
                [Mock(status_code=200, headers={"content-length": "4"}, url=dl_url, close=lambda: None)],
                [Mock(status_code=200, headers={"content-length": "8"}, url=dl_url, close=lambda: None)],
                [
                    Mock(status_code=405, headers={}, url=dl_url, close=lambda: None),
                    Mock(status_code=206, headers={"content-range": "bytes 4-7/8", "content-length": "4"}, url=dl_url, iter_content=Mock(return_value=[b"wxyz"]), close=lambda: None),
                ],
                [
                    Mock(status_code=405, headers={}, url=dl_url, close=lambda: None),
                    Mock(status_code=416, headers={"content-range": "bytes */4"}, url=dl_url, close=lambda: None),
                ],
            ]
            for seq in cases:
                with patch.object(win, "_session_request", side_effect=seq):
                    win._download_session_file(task, dl_url)
                assert task.status == "Error", task.status
                assert task.retry_count == 0
                assert Path(task.filepath).read_bytes() == b"abcd"
                assert Path(rv.meta_path(task.filepath)).exists()
    finally:
        srv.shutdown()
        win.close()

    # CLI path: partial 4 bytes with stored total=10 rejects 206/8, 200/8, and 416/*/4.
    cwd = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as root:
            os.chdir(root)
            link = "https://datanodes.to/cli_total.zip"
            dl_url = "https://cdn.example.invalid/cli_total.zip"
            Path("links").write_text(link, encoding="utf-8")
            Path("cli_total.zip").write_bytes(b"abcd")
            marker = Path(".platinumspoon-" + downloader.hashlib.sha256(link.encode()).hexdigest() + ".json")
            v = rv.RemoteValidator(
                state=rv.ValidatorState.UNVALIDATED, verified=False,
                source_id=rv.source_id(link), target_id=rv.target_id(dl_url),
            )
            marker.write_text(json.dumps({
                "filename": "cli_total.zip",
                "output_id": transfer.file_identity("cli_total.zip"),
                "total": 10,
                "validator": v.to_dict(),
            }), encoding="utf-8")
            with patch.object(downloader, "TurnstileSolver"):
                manager = downloader.DownloadManager("links")
            manager.solver.get_direct_link.return_value = {"direct_url": dl_url}
            manager.dl_session.get = Mock(side_effect=[
                Mock(status_code=206, headers={"content-range": "bytes 4-7/8", "content-length": "4"}, url=dl_url, iter_content=Mock(return_value=[b"wxyz"]), close=lambda: None),
                Mock(status_code=200, headers={"content-length": "8"}, url=dl_url, iter_content=Mock(return_value=[b"01234567"]), close=lambda: None),
                Mock(status_code=416, headers={"content-range": "bytes */4"}, url=dl_url, close=lambda: None),
            ])
            for _ in range(3):
                try:
                    manager.download_file(link)
                except rv.RemoteFileChanged:
                    pass
                else:
                    raise AssertionError("Expected RemoteFileChanged in CLI total conflict")
                assert Path("cli_total.zip").read_bytes() == b"abcd"
                assert marker.exists()
            manager.dl_session.close()
    finally:
        os.chdir(cwd)


def test_if_range_full_body_requires_matching_ids_and_staging():
    url = "https://example.invalid/file.bin"
    headers = {"ETag": '"stable"'}
    validator = rv.bind_or_verify(None, status=200, headers=headers, source_url=url, final_url=url)
    for staged, target in ((False, url), (True, None), (True, url + "?file=other")):
        try:
            rv.bind_or_verify(validator, status=200, headers=headers, source_url=url,
                              final_url=target, sent_if_range=True, has_local_bytes=True,
                              allow_staged_full_body=staged)
        except rv.RemoteFileChanged:
            pass
        else:
            raise AssertionError("Accepted an unverified or unstaged full response")


def test_matching_if_range_full_body_is_staged():
    import transfer

    app, win = _make_window()
    win.settings.update(max_connections=1, auto_retry_errors=False)
    url = "https://example.invalid/file.bin"
    headers = {"ETag": '"stable"', "content-length": "6"}
    validator = rv.bind_or_verify(None, status=200, headers=headers, source_url=url, final_url=url)
    try:
        for session in (False, True):
            with tempfile.TemporaryDirectory() as root:
                task = app.DownloadTask(url, root, "fallback")
                os.makedirs(task.save_dir, exist_ok=True)
                win._reserve(task)
                path = Path(task.filepath)
                path.write_bytes(b"abc")
                rv.save_transfer_meta(task.filepath, task.output_id, validator, total=6)
                old_id = task.output_id
                for payload in (b"abcd", b"toolong", b"abcdef"):
                    body_headers = headers if len(payload) <= 6 else {"ETag": '"stable"'}
                    response = Mock(status=200, status_code=200, url=url, headers=body_headers)
                    response.read.side_effect = [payload, b""]
                    chunks = iter([payload, b""])
                    response.iter_content.return_value = chunks
                    if session:
                        head = Mock(status_code=200, url=url, headers=headers)
                        with patch.object(win, "_session_request", side_effect=[head, response]) as request:
                            win._download_session_file(task, url)
                        assert request.call_args.kwargs["headers"]["If-Range"] == '"stable"'
                    else:
                        with patch.object(app.urllib.request, "urlopen", return_value=response) as request:
                            win._download_direct_file(task)
                        assert request.call_args.args[0].get_header("If-range") == '"stable"'
                    if len(payload) > 6:
                        if session:
                            assert next(chunks, None) == b"", "Read beyond oversized chunk"
                        else:
                            assert response.read.call_count == 1
                    if len(payload) != 6:
                        assert task.status == "Error" and path.read_bytes() == b"abc"
                        assert transfer.file_identity(task.filepath) == old_id
                        assert rv.load_transfer_meta(task.filepath, old_id) == (validator, 6)
                    else:
                        assert task.status == "Completed", task.error_message
                        assert path.read_bytes() == payload and task.output_id != old_id
                        assert not Path(rv.meta_path(task.filepath)).exists()
    finally:
        win.close()


def test_http_200_fallback_zero_and_short_bodies_preserve_partial_across_all_paths():
    import downloader
    import transfer

    # 1. Unit checks for explicit zero vs missing Content-Length and encoded resume.
    for offset, expected in ((4, 10), (4, 0)):
        try:
            transfer.response_plan(200, {"Content-Length": "0"}, offset, expected_total=expected)
        except rv.RemoteFileChanged:
            pass
        else:
            raise AssertionError(f"Expected RemoteFileChanged for CL=0 offset={offset} expected={expected}")
    assert transfer.response_plan(200, {}, 4, expected_total=10) == (0, 10)
    assert transfer.response_plan(200, {"Content-Length": "0"}, 0, expected_total=0) == (0, 0)
    assert transfer.session_response_plan(
        200, {"Content-Encoding": "gzip"}, 4, expected_total=10
    ) == (0, 10)

    # 2. Direct path (UNVALIDATED, 4-byte partial b"abcd", stored_total=10).
    mode_box = {"mode": "zero"}

    class FallbackHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):
            pass

        def do_GET(self):
            m = mode_box["mode"]
            if m == "zero":
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif m == "short_no_cl":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"xx")
            elif m == "truncated_cl10":
                self.send_response(200)
                self.send_header("Content-Length", "10")
                self.end_headers()
                self.wfile.write(b"xx")
            elif m == "ok_no_cl":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"0123456789")
            elif m == "ok_cl10":
                self.send_response(200)
                self.send_header("Content-Length", "10")
                self.end_headers()
                self.wfile.write(b"0123456789")

    base, srv = _serve_handler(FallbackHandler)
    app, win = _make_window()
    win.settings["max_connections"] = 1
    try:
        # Case A (CL=0) and Case B (no CL, 2-byte body) are non-retryable and preserve partial.
        win.settings["auto_retry_errors"] = True
        for m in ("zero", "short_no_cl"):
            with tempfile.TemporaryDirectory() as d:
                url = f"{base}/{m}.bin"
                task = app.DownloadTask(url, d, "fb")
                os.makedirs(task.save_dir, exist_ok=True)
                win._reserve(task)
                Path(task.filepath).write_bytes(b"abcd")
                task.downloaded_bytes = 4
                v = rv.RemoteValidator(
                    state=rv.ValidatorState.UNVALIDATED, verified=False,
                    source_id=rv.source_id(url), target_id=rv.target_id(url),
                )
                rv.save_transfer_meta(task.filepath, task.output_id, v, total=10)
                mode_box["mode"] = m
                win._download_direct_file(task)
                assert task.status == "Error", (m, task.status)
                assert task.retry_count == 0, (m, task.retry_count)
                assert task.downloaded_bytes == 4, (m, task.downloaded_bytes)
                assert Path(task.filepath).read_bytes() == b"abcd"
                assert Path(rv.meta_path(task.filepath)).exists()
                assert sorted(os.listdir(task.save_dir)) == sorted([
                    os.path.basename(task.filepath),
                    os.path.basename(rv.meta_path(task.filepath)),
                ])

        # Mid-stream truncation (CL=10, 2-byte body) preserves partial and leaves no temp file.
        win.settings["auto_retry_errors"] = False
        with tempfile.TemporaryDirectory() as d:
            url = f"{base}/trunc.bin"
            task = app.DownloadTask(url, d, "fb_trunc")
            os.makedirs(task.save_dir, exist_ok=True)
            win._reserve(task)
            Path(task.filepath).write_bytes(b"abcd")
            v = rv.RemoteValidator(
                state=rv.ValidatorState.UNVALIDATED, verified=False,
                source_id=rv.source_id(url), target_id=rv.target_id(url),
            )
            rv.save_transfer_meta(task.filepath, task.output_id, v, total=10)
            mode_box["mode"] = "truncated_cl10"
            win._download_direct_file(task)
            assert task.status == "Error"
            assert Path(task.filepath).read_bytes() == b"abcd"
            assert Path(rv.meta_path(task.filepath)).exists()
            assert sorted(os.listdir(task.save_dir)) == sorted([
                os.path.basename(task.filepath),
                os.path.basename(rv.meta_path(task.filepath)),
            ])

        # Legitimate full-body HTTP 200 fallback (with and without CL) succeeds cleanly.
        for m in ("ok_no_cl", "ok_cl10"):
            with tempfile.TemporaryDirectory() as d:
                url = f"{base}/{m}.bin"
                task = app.DownloadTask(url, d, "fb_ok")
                os.makedirs(task.save_dir, exist_ok=True)
                win._reserve(task)
                Path(task.filepath).write_bytes(b"abcd")
                task.downloaded_bytes = 4
                v = rv.RemoteValidator(
                    state=rv.ValidatorState.UNVALIDATED, verified=False,
                    source_id=rv.source_id(url), target_id=rv.target_id(url),
                )
                rv.save_transfer_meta(task.filepath, task.output_id, v, total=10)
                mode_box["mode"] = m
                win._download_direct_file(task)
                assert task.status == "Completed", (m, task.error_message)
                assert Path(task.filepath).read_bytes() == b"0123456789"
                assert not Path(rv.meta_path(task.filepath)).exists()
                assert task.output_id == transfer.file_identity(task.filepath)
                assert transfer.removal_plan(task).owns_output is True
                assert os.listdir(task.save_dir) == [os.path.basename(task.filepath)]

        # 3. Session path (UNVALIDATED, 4-byte partial b"abcd", stored_total=10).
        win.settings["auto_retry_errors"] = True
        link = "https://datanodes.to/abc/fb.bin"
        dl_url = "https://cdn.example.invalid/fb.bin"
        with tempfile.TemporaryDirectory() as d:
            task = app.DownloadTask(link, d, "fb_session")
            os.makedirs(task.save_dir, exist_ok=True)
            win._reserve(task)
            Path(task.filepath).write_bytes(b"abcd")
            v = rv.RemoteValidator(
                state=rv.ValidatorState.UNVALIDATED, verified=False,
                source_id=rv.source_id(link), target_id=rv.target_id(dl_url),
            )
            rv.save_transfer_meta(task.filepath, task.output_id, v, total=10)
            bad_cases = [
                [Mock(status_code=200, headers={"content-length": "0"}, url=dl_url, close=lambda: None)],
                [
                    Mock(status_code=405, headers={}, url=dl_url, close=lambda: None),
                    Mock(status_code=200, headers={"content-length": "0"}, url=dl_url, iter_content=Mock(return_value=[]), close=lambda: None),
                ],
                [
                    Mock(status_code=405, headers={}, url=dl_url, close=lambda: None),
                    Mock(status_code=200, headers={}, url=dl_url, iter_content=Mock(return_value=[b"xx"]), close=lambda: None),
                ],
            ]
            for seq in bad_cases:
                with patch.object(win, "_session_request", side_effect=seq):
                    win._download_session_file(task, dl_url)
                assert task.status == "Error", task.status
                assert task.retry_count == 0
                assert Path(task.filepath).read_bytes() == b"abcd"
                assert Path(rv.meta_path(task.filepath)).exists()
                assert sorted(os.listdir(task.save_dir)) == sorted([
                    os.path.basename(task.filepath),
                    os.path.basename(rv.meta_path(task.filepath)),
                ])

            # Legitimate full-body fallback succeeds on session path.
            ok_seq = [
                Mock(status_code=405, headers={}, url=dl_url, close=lambda: None),
                Mock(status_code=200, headers={}, url=dl_url, iter_content=Mock(return_value=[b"0123456789"]), close=lambda: None),
            ]
            with patch.object(win, "_session_request", side_effect=ok_seq):
                win._download_session_file(task, dl_url)
            assert task.status == "Completed", task.error_message
            assert Path(task.filepath).read_bytes() == b"0123456789"
            assert not Path(rv.meta_path(task.filepath)).exists()
            assert task.output_id == transfer.file_identity(task.filepath)
    finally:
        srv.shutdown()
        srv.server_close()
        win.close()

    # 4. CLI path (UNVALIDATED, 4-byte partial b"abcd", marker total=10).
    cwd = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as root:
            os.chdir(root)
            link = "https://datanodes.to/cli_fb.zip"
            dl_url = "https://cdn.example.invalid/cli_fb.zip"
            Path("links").write_text(link, encoding="utf-8")
            Path("cli_fb.zip").write_bytes(b"abcd")
            marker = Path(".platinumspoon-" + downloader.hashlib.sha256(link.encode()).hexdigest() + ".json")
            v = rv.RemoteValidator(
                state=rv.ValidatorState.UNVALIDATED, verified=False,
                source_id=rv.source_id(link), target_id=rv.target_id(dl_url),
            )
            marker.write_text(json.dumps({
                "filename": "cli_fb.zip",
                "output_id": transfer.file_identity("cli_fb.zip"),
                "total": 10,
                "validator": v.to_dict(),
            }), encoding="utf-8")
            with patch.object(downloader, "TurnstileSolver"):
                manager = downloader.DownloadManager("links")
            manager.solver.get_direct_link.return_value = {"direct_url": dl_url}
            manager.dl_session.get = Mock(side_effect=[
                Mock(status_code=200, headers={"content-length": "0"}, url=dl_url, iter_content=Mock(return_value=[]), close=lambda: None),
                Mock(status_code=200, headers={}, url=dl_url, iter_content=Mock(return_value=[b"xx"]), close=lambda: None),
                Mock(status_code=200, headers={}, url=dl_url, iter_content=Mock(return_value=[b"0123456789"]), close=lambda: None),
            ])
            for _ in range(2):
                try:
                    manager.download_file(link)
                except rv.RemoteFileChanged:
                    pass
                else:
                    raise AssertionError("Expected RemoteFileChanged on CLI HTTP 200 fallback")
                assert Path("cli_fb.zip").read_bytes() == b"abcd"
                assert marker.exists()
                assert sorted(os.listdir(root)) == sorted(["links", "cli_fb.zip", marker.name])

            # Legitimate full-body fallback succeeds on CLI path.
            assert manager.download_file(link) is True
            assert Path("cli_fb.zip").read_bytes() == b"0123456789"
            assert not marker.exists()
            assert sorted(os.listdir(root)) == sorted(["links", "cli_fb.zip"])
            manager.dl_session.close()
    finally:
        os.chdir(cwd)


def test_staged_replacement_checks_original_stamp_and_permissions():
    import transfer

    with tempfile.TemporaryDirectory() as d:
        path = Path(d, "partial")
        for action in ("edit", "remove", "symlink", "success"):
            path.write_bytes(b"abcd")
            if os.name == "posix":
                path.chmod(0o640)
            owner = transfer.file_identity(path)
            stamp = transfer.file_stamp(path)
            try:
                with transfer.staged_replacement(path, owner, stamp) as (out, commit):
                    out.write(b"replacement")
                    if action == "edit":
                        path.write_bytes(b"modified")
                    elif action == "remove":
                        path.unlink()
                    elif action == "symlink":
                        if os.name != "posix":
                            continue
                        path.unlink()
                        path.symlink_to("missing-target")
                    size, new_owner = commit(11)
            except transfer.DestinationChanged:
                if action == "edit":
                    assert path.read_bytes() == b"modified"
                elif action == "remove":
                    assert not os.path.lexists(path)
                else:
                    assert action == "symlink" and path.is_symlink()
                    path.unlink()
            else:
                assert action == "success" and size == 11
                assert new_owner == transfer.file_identity(path)
                if os.name == "posix":
                    assert path.stat().st_mode & 0o777 == 0o640
            assert set(os.listdir(d)) <= {"partial"}


def test_staged_replacement_preserves_swapped_temp_path():
    import transfer

    if os.name != "posix":
        return  # This fixture renames an open file.
    with tempfile.TemporaryDirectory() as d:
        path = Path(d, "partial")
        path.write_bytes(b"abcd")
        owner = transfer.file_identity(path)
        stamp = transfer.file_stamp(path)
        for finish in (False, True):
            try:
                with transfer.staged_replacement(path, owner, stamp) as (out, commit):
                    out.write(b"replacement")
                    tmp, = (p for p in path.parent.iterdir() if p != path)
                    moved = Path(d, "moved")
                    tmp.rename(moved)
                    tmp.write_bytes(b"other file!")
                    if finish:
                        commit(11)
                        raise AssertionError("Replaced partial with an unrelated file")
            except transfer.DestinationChanged:
                assert finish
            assert tmp.read_bytes() == b"other file!"
            assert path.read_bytes() == b"abcd"
            tmp.unlink()
            moved.unlink()


def test_replacement_stop_at_end_of_stream_keeps_partial():
    app, win = _make_window()
    try:
        for flag, status in (("pause_flag", "Paused"), ("cancel_flag", "Cancelled")):
            with tempfile.TemporaryDirectory() as d:
                link = "https://datanodes.to/abc/stop.bin"
                url = "https://cdn.example.invalid/stop.bin"
                task = app.DownloadTask(link, d, "stop_session")
                os.makedirs(task.save_dir, exist_ok=True)
                win._reserve(task)
                path = Path(task.filepath)
                path.write_bytes(b"abcd")
                owner = list(task.output_id)
                task.downloaded_bytes, task.total_bytes, task.progress = 4, 10, 40.0

                def chunks():
                    yield b"0123456789"
                    if flag == "cancel_flag":
                        task.cancel_flag = True

                real_fsync = os.fsync

                def pause_during_sync(fd):
                    real_fsync(fd)
                    if flag == "pause_flag" and task.downloaded_bytes == 10:
                        task.pause_flag = True

                responses = [
                    Mock(status_code=405, headers={}, url=url),
                    Mock(status_code=200, headers={"content-length": "10"}, url=url,
                         iter_content=Mock(return_value=chunks())),
                ]
                with patch.object(win, "_session_request", side_effect=responses), \
                        patch("os.fsync", side_effect=pause_during_sync):
                    win._download_session_file(task, url)
                assert task.status == status, task.status
                assert task.output_id == owner and path.read_bytes() == b"abcd"
                assert (task.downloaded_bytes, task.total_bytes, task.progress) == (4, 10, 40)
                assert list(path.parent.iterdir()) == [path]
    finally:
        win.close()


def test_staged_replacement_end_to_end_midstream_swap_and_postcommit_cleanup():
    import downloader
    import transfer

    class Full200Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "10")
            self.end_headers()
            self.wfile.write(b"0123456789")

    base, srv = _serve_handler(Full200Handler)
    app, win = _make_window()
    win.settings["max_connections"] = 1
    win.settings["auto_retry_errors"] = True
    try:
        # 1. Direct path: deterministic mid-stream swap aborts non-retryably and preserves occupant + meta.
        with tempfile.TemporaryDirectory() as d:
            url = f"{base}/swap.bin"
            task = app.DownloadTask(url, d, "swap_direct")
            os.makedirs(task.save_dir, exist_ok=True)
            win._reserve(task)
            Path(task.filepath).write_bytes(b"abcd")
            task.downloaded_bytes = 4
            task.total_bytes = 10
            task.progress = 40.0
            old_id = list(task.output_id)
            v = rv.RemoteValidator(
                state=rv.ValidatorState.UNVALIDATED, verified=False,
                source_id=rv.source_id(url), target_id=rv.target_id(url),
            )
            rv.save_transfer_meta(task.filepath, task.output_id, v, total=10)

            meta_before = Path(rv.meta_path(task.filepath)).read_bytes()
            moved = Path(d, "original")
            swapped = {"done": False}
            real_consume = win.limiter.consume

            def swap_midstream(n):
                real_consume(n)
                if not swapped["done"]:
                    swapped["done"] = True
                    alt = Path(task.save_dir, "occupant.tmp")
                    Path(task.filepath).rename(moved)
                    alt.write_bytes(b"DIRECT_OCCUPANT")
                    alt.replace(task.filepath)

            with patch.object(win.limiter, "consume", side_effect=swap_midstream):
                win._download_direct_file(task)
            assert swapped["done"] is True
            assert task.status == "Error", task.status
            assert task.retry_count == 0, task.retry_count
            assert task.output_id == old_id
            assert task.downloaded_bytes == 4 and task.total_bytes == 10 and task.progress == 40.0
            assert Path(task.filepath).read_bytes() == b"DIRECT_OCCUPANT"
            assert moved.read_bytes() == b"abcd"
            assert Path(rv.meta_path(task.filepath)).read_bytes() == meta_before
            assert sorted(os.listdir(task.save_dir)) == sorted([
                os.path.basename(task.filepath),
                os.path.basename(rv.meta_path(task.filepath)),
            ])

        # 2. Direct path: post-commit metadata cleanup failure keeps new ownership and progress.
        with tempfile.TemporaryDirectory() as d:
            url = f"{base}/postcommit.bin"
            task = app.DownloadTask(url, d, "postcommit_direct")
            os.makedirs(task.save_dir, exist_ok=True)
            win._reserve(task)
            Path(task.filepath).write_bytes(b"abcd")
            task.downloaded_bytes = 4
            task.total_bytes = 10
            task.progress = 40.0
            old_id = list(task.output_id)
            v = rv.RemoteValidator(
                state=rv.ValidatorState.UNVALIDATED, verified=False,
                source_id=rv.source_id(url), target_id=rv.target_id(url),
            )
            rv.save_transfer_meta(task.filepath, task.output_id, v, total=10)

            seen_at_cleanup = []
            def fail_cleanup(path, oid):
                seen_at_cleanup.append((list(task.output_id), list(oid)))
                raise OSError("simulated cleanup failure")

            with patch.object(app, "remove_owned_meta", side_effect=fail_cleanup):
                win._download_direct_file(task)
            new_id = transfer.file_identity(task.filepath)
            assert Path(task.filepath).read_bytes() == b"0123456789"
            assert seen_at_cleanup == [(new_id, old_id)], seen_at_cleanup
            assert task.output_id == new_id
            assert transfer.removal_plan(task).owns_output is True
            assert task.downloaded_bytes == 10 and task.total_bytes == 10 and task.progress == 100
            assert task.status == "Error" and task.retry_count == 0
            assert sorted(os.listdir(task.save_dir)) == sorted([
                os.path.basename(task.filepath),
                os.path.basename(rv.meta_path(task.filepath)),
            ])

        # 3. Session path: deterministic mid-stream swap and post-commit cleanup failure.
        link = "https://datanodes.to/abc/swap_s.bin"
        dl_url = "https://cdn.example.invalid/swap_s.bin"
        with tempfile.TemporaryDirectory() as d:
            task = app.DownloadTask(link, d, "swap_session")
            os.makedirs(task.save_dir, exist_ok=True)
            win._reserve(task)
            Path(task.filepath).write_bytes(b"abcd")
            task.downloaded_bytes = 4
            task.total_bytes = 10
            task.progress = 40.0
            old_id = list(task.output_id)
            v = rv.RemoteValidator(
                state=rv.ValidatorState.UNVALIDATED, verified=False,
                source_id=rv.source_id(link), target_id=rv.target_id(dl_url),
            )
            rv.save_transfer_meta(task.filepath, task.output_id, v, total=10)

            def swap_chunks():
                yield b"01234"
                alt = Path(task.save_dir, "occupant.tmp")
                alt.write_bytes(b"SESSION_OCCUPANT")
                alt.replace(task.filepath)
                yield b"56789"

            seq = [
                Mock(status_code=405, headers={}, url=dl_url, close=lambda: None),
                Mock(status_code=200, headers={"content-length": "10"}, url=dl_url,
                     iter_content=Mock(return_value=swap_chunks()), close=lambda: None),
            ]
            with patch.object(win, "_session_request", side_effect=seq):
                win._download_session_file(task, dl_url)
            assert task.status == "Error" and task.retry_count == 0
            assert task.output_id == old_id
            assert task.downloaded_bytes == 4 and task.total_bytes == 10 and task.progress == 40.0
            assert Path(task.filepath).read_bytes() == b"SESSION_OCCUPANT"
            assert Path(rv.meta_path(task.filepath)).exists()
            assert sorted(os.listdir(task.save_dir)) == sorted([
                os.path.basename(task.filepath),
                os.path.basename(rv.meta_path(task.filepath)),
            ])

        with tempfile.TemporaryDirectory() as d:
            task = app.DownloadTask(link, d, "postcommit_session")
            os.makedirs(task.save_dir, exist_ok=True)
            win._reserve(task)
            Path(task.filepath).write_bytes(b"abcd")
            task.downloaded_bytes = 4
            task.total_bytes = 10
            task.progress = 40.0
            old_id = list(task.output_id)
            v = rv.RemoteValidator(
                state=rv.ValidatorState.UNVALIDATED, verified=False,
                source_id=rv.source_id(link), target_id=rv.target_id(dl_url),
            )
            rv.save_transfer_meta(task.filepath, task.output_id, v, total=10)

            seen_at_cleanup = []
            def fail_session_cleanup(path, oid):
                seen_at_cleanup.append((list(task.output_id), list(oid)))
                raise OSError("simulated session cleanup failure")

            seq = [
                Mock(status_code=405, headers={}, url=dl_url, close=lambda: None),
                Mock(status_code=200, headers={"content-length": "10"}, url=dl_url,
                     iter_content=Mock(return_value=[b"0123456789"]), close=lambda: None),
            ]
            with patch.object(win, "_session_request", side_effect=seq), \
                    patch.object(app, "remove_owned_meta", side_effect=fail_session_cleanup):
                win._download_session_file(task, dl_url)
            new_id = transfer.file_identity(task.filepath)
            assert Path(task.filepath).read_bytes() == b"0123456789"
            assert seen_at_cleanup == [(new_id, old_id)], seen_at_cleanup
            assert task.output_id == new_id
            assert transfer.removal_plan(task).owns_output is True
            assert task.downloaded_bytes == 10 and task.total_bytes == 10 and task.progress == 100
            assert task.status == "Error" and task.retry_count == 0
    finally:
        srv.shutdown()
        srv.server_close()
        win.close()

    # 4. CLI path: deterministic mid-stream swap raises DestinationChanged and preserves occupant + marker.
    cwd = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as root:
            os.chdir(root)
            link = "https://datanodes.to/cli_swap.zip"
            dl_url = "https://cdn.example.invalid/cli_swap.zip"
            Path("links").write_text(link, encoding="utf-8")
            Path("cli_swap.zip").write_bytes(b"abcd")
            marker = Path(".platinumspoon-" + downloader.hashlib.sha256(link.encode()).hexdigest() + ".json")
            v = rv.RemoteValidator(
                state=rv.ValidatorState.UNVALIDATED, verified=False,
                source_id=rv.source_id(link), target_id=rv.target_id(dl_url),
            )
            marker.write_text(json.dumps({
                "filename": "cli_swap.zip",
                "output_id": transfer.file_identity("cli_swap.zip"),
                "total": 10,
                "validator": v.to_dict(),
            }), encoding="utf-8")
            with patch.object(downloader, "TurnstileSolver"):
                manager = downloader.DownloadManager("links")
            manager.solver.get_direct_link.return_value = {"direct_url": dl_url}

            def cli_swap_chunks():
                yield b"01234"
                alt = Path("occupant.tmp")
                alt.write_bytes(b"CLI_OCCUPANT")
                alt.replace("cli_swap.zip")
                yield b"56789"

            manager.dl_session.get = Mock(return_value=Mock(
                status_code=200,
                headers={"content-length": "10"},
                url=dl_url,
                iter_content=Mock(return_value=cli_swap_chunks()),
                close=lambda: None,
            ))
            try:
                manager.download_file(link)
            except transfer.DestinationChanged:
                pass
            else:
                raise AssertionError("Expected DestinationChanged on CLI mid-stream swap")
            assert Path("cli_swap.zip").read_bytes() == b"CLI_OCCUPANT"
            assert marker.exists()
            assert sorted(os.listdir(root)) == sorted(["links", "cli_swap.zip", marker.name])
            manager.dl_session.close()
    finally:
        os.chdir(cwd)


def test_session_fresh_head_zero_get_positive_and_strict_resume_totals():
    app, win = _make_window()
    win.settings["auto_retry_errors"] = True
    link = "https://datanodes.to/abc/head0.bin"
    dl_url = "https://cdn.example.invalid/head0.bin"
    try:
        # 1. Fresh download: HEAD Content-Length: 0 followed by GET positive length succeeds.
        with tempfile.TemporaryDirectory() as d:
            task = app.DownloadTask(link, d, "head0_fresh")
            seq = [
                Mock(status_code=200, headers={"content-length": "0"}, url=dl_url, close=lambda: None),
                Mock(status_code=200, headers={"content-length": "10"}, url=dl_url,
                     iter_content=Mock(return_value=[b"0123456789"]), close=lambda: None),
            ]
            with patch.object(win, "_session_request", side_effect=seq):
                win._download_session_file(task, dl_url)
            assert task.status == "Completed", task.error_message
            assert task.downloaded_bytes == 10 and task.total_bytes == 10
            assert Path(task.filepath).read_bytes() == b"0123456789"
            assert not Path(rv.meta_path(task.filepath)).exists()

        # 2. Fresh download: positive HEAD length conflicting with GET still fails closed.
        with tempfile.TemporaryDirectory() as d:
            task = app.DownloadTask(link, d, "head10_conflict")
            seq = [
                Mock(status_code=200, headers={"content-length": "10"}, url=dl_url, close=lambda: None),
                Mock(status_code=200, headers={"content-length": "12"}, url=dl_url,
                     iter_content=Mock(return_value=[b"0123456789ab"]), close=lambda: None),
            ]
            with patch.object(win, "_session_request", side_effect=seq):
                win._download_session_file(task, dl_url)
            assert task.status == "Error" and task.retry_count == 0

        # 3. Resume with known stored total (both non-empty and 0-byte local) rejects HEAD 0.
        for initial_bytes in (b"abcd", b""):
            with tempfile.TemporaryDirectory() as d:
                task = app.DownloadTask(link, d, "head0_resume_known")
                os.makedirs(task.save_dir, exist_ok=True)
                win._reserve(task)
                if initial_bytes:
                    Path(task.filepath).write_bytes(initial_bytes)
                v = rv.RemoteValidator(
                    state=rv.ValidatorState.UNVALIDATED, verified=False,
                    source_id=rv.source_id(link), target_id=rv.target_id(dl_url),
                )
                rv.save_transfer_meta(task.filepath, task.output_id, v, total=10)
                seq = [
                    Mock(status_code=200, headers={"content-length": "0"}, url=dl_url, close=lambda: None),
                ]
                with patch.object(win, "_session_request", side_effect=seq):
                    win._download_session_file(task, dl_url)
                assert task.status == "Error" and task.retry_count == 0
                assert Path(task.filepath).read_bytes() == initial_bytes
                assert Path(rv.meta_path(task.filepath)).exists()

        # 4. Legacy resume (partial bytes, no stored total) rejects HEAD 0.
        with tempfile.TemporaryDirectory() as d:
            task = app.DownloadTask(link, d, "head0_resume_legacy")
            os.makedirs(task.save_dir, exist_ok=True)
            win._reserve(task)
            Path(task.filepath).write_bytes(b"abcd")
            seq = [
                Mock(status_code=200, headers={"content-length": "0"}, url=dl_url, close=lambda: None),
            ]
            with patch.object(win, "_session_request", side_effect=seq):
                win._download_session_file(task, dl_url)
            assert task.status == "Error" and task.retry_count == 0
            assert Path(task.filepath).read_bytes() == b"abcd"
    finally:
        win.close()


def test_host_resume_after_reopen():
    import re
    import segmented

    data = b"abcdefghijkl"
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("ETag", '"same"')
            self.end_headers()

        def do_GET(self):
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
            start, end = int(match[1]), int(match[2] or len(data) - 1)
            requests.append((start, end))
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            self.send_header("Content-Length", str(end + 1 - start))
            self.send_header("ETag", '"same"')
            self.end_headers()
            self.wfile.write(data[start:end + 1])

    base, server = _serve_handler(Handler)
    try:
        for mode in ("session", "segmented", "direct"):
            for changed in (False, True):
                with tempfile.TemporaryDirectory() as root, patch("platinumspoon.get_history_path",
                                                                 return_value=os.path.join(root, "queue.json")):
                    app, win = _make_window()
                    host = "fuckingfast.co" if mode == "session" else "filekeeper.net"
                    task = app.DownloadTask(f"https://{host}/file.zip", root, "test")
                    os.makedirs(task.save_dir)
                    win._reserve(task)
                    path = Path(task.filepath)
                    validator = rv.bind_or_verify(None, status=206, headers={"ETag": '"same"'},
                                                  source_url=task.link, final_url=base + "/old")
                    task.segmented = mode == "segmented"
                    partial = data[:4] + (b"\0" * 4 + data[8:10] if task.segmented else b"")
                    if changed:
                        partial = partial[:-1] + b"!"
                    path.write_bytes(partial)
                    if task.segmented:
                        meta = Path(segmented.state_path(task.filepath))
                        meta.write_text(json.dumps(dict(output_id=task.output_id, total=len(data),
                            segments=[[0, 8, 4], [8, 12, 10]], validator=validator.to_dict())))
                    else:
                        rv.save_transfer_meta(task.filepath, task.output_id, validator, len(data))
                        meta = Path(rv.meta_path(task.filepath))
                    before = meta.read_bytes()
                    task.status = "Downloading"
                    win.add_task_to_ui(task)
                    win.settings["close_to_tray"] = False
                    win.close()
                    app, win = _make_window()
                    try:
                        task, = win.tasks
                        assert task.status == "Paused"
                        task.pause_flag = False
                        win.settings["max_connections"] = 1
                        win.settings["auto_retry_errors"] = False
                        requests.clear()
                        task._dl_url = base + "/new"
                        if mode == "session":
                            win._download_session_file(task, task._dl_url)
                        else:
                            win._download_direct_file(task, task._dl_url)
                        if changed:
                            assert task.status == "Error" and "RemoteFileChanged" in task.error_message
                            assert path.read_bytes() == partial and meta.read_bytes() == before
                        else:
                            assert task.status == "Completed", (mode, task.error_message)
                            assert path.read_bytes() == data and not meta.exists()
                            assert (0, 3) in requests
                            if mode == "segmented":
                                assert (8, 9) in requests and (4, 7) in requests and (10, 11) in requests
                            else:
                                assert (4, 11) in requests
                    finally:
                        win.close()
    finally:
        server.shutdown()
        server.server_close()


def test_failed_host_probe_keeps_normal_resume():
    app, win = _make_window()
    try:
        win.settings["max_connections"] = 1
        with tempfile.TemporaryDirectory() as root:
            task = app.DownloadTask("https://filekeeper.net/file.zip", root, "test")
            os.makedirs(task.save_dir)
            win._reserve(task)
            task._dl_url = "https://example.invalid/redirect"
            path = Path(task.filepath)
            path.write_bytes(b"abc")
            target = "https://example.invalid/stable"
            validator = rv.bind_or_verify(None, status=200, headers={"ETag": '"same"'},
                                          source_url=task.link, final_url=target)
            rv.save_transfer_meta(task.filepath, task.output_id, validator, 6)
            body = Mock(status=206, headers={"ETag": '"same"', "Content-Range": "bytes 3-5/6"})
            body.geturl.return_value = target
            body.read.side_effect = [b"def", b""]
            with patch.object(app, "probe_metadata", side_effect=OSError("probe refused")), \
                    patch.object(app.urllib.request, "urlopen", return_value=body):
                win._download_direct_file(task, task._dl_url)
            assert task.status == "Completed" and path.read_bytes() == b"abcdef"
    finally:
        win.close()


def test_pause_during_segmented_recheck_keeps_checkpoint():
    import segmented
    with tempfile.TemporaryDirectory() as root:
        path = Path(root, "test.bin")
        path.write_bytes(b"abc")
        source = "https://filekeeper.net/file.zip"
        old = rv.bind_or_verify(None, status=206, headers={"ETag": '"same"'},
                                source_url=source, final_url="https://example.invalid/old")
        meta = Path(segmented.state_path(str(path)))
        meta.write_text(json.dumps(dict(total=6, segments=[[0, 6, 3]], validator=old.to_dict())))
        before = meta.read_bytes()
        paused = threading.Event()

        def stop(current, ranges, final_url):
            paused.set()
            return current

        url = "https://example.invalid/new"
        probe = segmented.ProbeResult(6, True, etag='"same"', final_url=url, status=206)
        result = segmented.SegmentedDownload(
            url, str(path), 6, source_url=source, probe_meta=probe,
            check_resume=stop, should_stop=paused.is_set).run()
        assert paused.is_set() and result is False
        assert path.read_bytes() == b"abc" and meta.read_bytes() == before


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)} passed")
