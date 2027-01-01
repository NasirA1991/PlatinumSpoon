"""Command-line downloader for browser-resolved links."""
import concurrent.futures
import contextlib
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

from curl_cffi import requests as curl_requests
from cf_turnstile import TurnstileSolver
from host_providers import (
    ProviderError, ResolutionKind, UnsupportedLink, WorkerContext,
    default_registry, ensure_declared_mode,
)
from host_providers.browser_adapter import (
    RedirectError, request_with_safe_redirects,
)
from providers import filename_from_link
from remote_validator import (
    RemoteFileChanged, RemoteValidator, bind_or_verify, get_header,
    if_range_value, parse_strong_etag, response_final_url, sync_parent_dir,
)
from segmented import content_range_total, parse_content_range
from transfer import (
    open_destination, require_destination, DestinationChanged,
    file_stamp, check_size, encoded_body, redact_sensitive_text,
    reserve_destination, session_response_plan, staged_replacement, write_staged_chunk,
)
from user_stats import atomic_write_json


def cli_provider(line, registry=None):
    """The provider eligible for a CLI input line.

    Only explicitly enabled browser providers may enter the CLI queue.
    Registering a desktop provider must not expand command-line support.
    """
    provider = (registry or default_registry()).lookup(line)
    if (provider.resolution_kind is not ResolutionKind.BROWSER
            or not getattr(provider, "cli_enabled", False)):
        raise UnsupportedLink("Use the desktop app for this link type.")
    return provider


def resolve_cli_line(line, cli_context, registry=None):
    provider = cli_provider(line, registry=registry)
    return ensure_declared_mode(
        provider, provider.resolve(line, cli_context))


class DownloadManager:
    def __init__(self, links_file, max_workers=3, chunk_size=65536):
        self.max_workers = max_workers
        self.chunk_size = chunk_size
        self.registry = default_registry()
        self.solver = TurnstileSolver()
        self.dl_session = curl_requests.Session(
            impersonate="chrome", discard_cookies=True)
        self.lock = threading.Lock()
        with open(links_file, encoding="utf-8-sig") as f:
            self.links = list(dict.fromkeys(line.strip() for line in f if line.strip()))

    def _get_following_safe_redirects(self, url, *, headers, cookies):
        """Compatibility wrapper over the shared redirect/cookie policy."""
        return request_with_safe_redirects(
            self.dl_session, "GET", url, headers=headers, cookies=cookies,
            stream=True, timeout=60)

    def download_file(self, link):
        provider = self.registry.lookup(link)
        context = WorkerContext(
            should_cancel=lambda: False, browser=self.solver)
        resolved = ensure_declared_mode(
            provider, provider.resolve(link, context))
        url = resolved.url
        headers = {}
        if resolved.user_agent:
            headers["User-Agent"] = resolved.user_agent
        cookies = dict(resolved.cookies)
        name = filename_from_link(link)
        key = hashlib.sha256(link.encode()).hexdigest()
        marker = Path(f".platinumspoon-{key}.json")
        task = SimpleNamespace(filepath=name, filename=name, output_id=None, segmented=False)
        stored_validator = None
        stored_total = 0
        if marker.is_file():
            saved = json.loads(marker.read_text(encoding="utf-8"))
            path = saved["filename"]
            if path != os.path.basename(path) or path in ("", ".", ".."):
                raise ValueError("Invalid resume filename")
            task.filepath = task.filename = path
            task.output_id = saved["output_id"]
            if saved.get("validator") is not None:
                stored_validator = RemoteValidator.from_dict(saved["validator"])
            raw_total = saved.get("total", 0)
            if type(raw_total) is int and raw_total >= 0:
                stored_total = raw_total
        previous_owner = task.output_id
        reserve_destination(task)
        if previous_owner is None or task.output_id != previous_owner:
            stored_validator = None
            stored_total = 0

        def _write_marker(validator=None, total_val=0):
            payload = {"filename": task.filename, "output_id": task.output_id}
            if validator is not None:
                payload["validator"] = validator.to_dict()
            if total_val:
                payload["total"] = int(total_val)
            atomic_write_json(marker, payload)
            sync_parent_dir(str(marker))

        _write_marker(stored_validator, stored_total)
        original_stamp = file_stamp(task.filepath)
        offset = os.path.getsize(task.filepath)
        if stored_total and offset > stored_total:
            raise RemoteFileChanged(
                f"The partial file ({offset} bytes) exceeds the recorded download size "
                f"({stored_total} bytes). Your partial file was kept."
            )
        legacy_partial = bool(offset > 0 and stored_validator is None)
        sent_if_range = False
        if offset:
            headers["Range"] = f"bytes={offset}-"
            ir = if_range_value(stored_validator)
            if ir is not None:
                headers["If-Range"] = ir
                sent_if_range = True
        response = self._get_following_safe_redirects(url, headers=headers, cookies=cookies)
        if offset and response.status_code == 416 and not response.headers.get("content-range"):
            response.close()
            # Keep the rejected file. Point the marker at the exclusive new
            # destination before a second request can write a single byte.
            reserve_destination(task, fresh=True)
            original_stamp = file_stamp(task.filepath)
            stored_validator = None
            stored_total = 0
            legacy_partial = False
            sent_if_range = False
            _write_marker(None, 0)
            offset = 0
            headers.pop("Range", None)
            headers.pop("If-Range", None)
            response = self._get_following_safe_redirects(url, headers=headers, cookies=cookies)
        with contextlib.closing(response) as response:
            final_url = response_final_url(response, url)
            server_total = (
                content_range_total(response.headers.get("content-range"))
                if response.status_code == 416 else 0
            )
            if response.status_code == 416 and offset and server_total:
                if stored_total and server_total != stored_total:
                    raise RemoteFileChanged(
                        f"Remote file size changed from {stored_total} to {server_total} bytes. "
                        "Your partial file was kept."
                    )
                if offset > server_total:
                    raise RemoteFileChanged(
                        f"The partial file was {offset} bytes but the server file "
                        f"is {server_total} bytes. File kept. Review it before using Force Redownload."
                    )
            if (response.status_code == 416 and offset and server_total == offset):
                if stored_validator is not None:
                    raw_etag = get_header(response.headers, "ETag")
                    if stored_validator.etag is not None and raw_etag is None:
                        probe_headers = {**headers, "Range": "bytes=0-0", "If-Range": if_range_value(stored_validator)}
                        probe_resp = self._get_following_safe_redirects(url, headers=probe_headers, cookies=cookies)
                        with contextlib.closing(probe_resp) as pr:
                            if pr.status_code not in (200, 206):
                                raise RemoteFileChanged(
                                    f"Could not verify completed download (HTTP {pr.status_code}). Your file was kept."
                                )
                            if pr.status_code == 206:
                                cr = parse_content_range(get_header(pr.headers, "Content-Range"))
                                if not cr or cr[2] != offset:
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
                                    if parsed_cl != offset:
                                        raise RemoteFileChanged(
                                            "Remote file size changed before completion could be verified. Your file was kept."
                                        )
                            bind_or_verify(
                                stored_validator,
                                status=pr.status_code,
                                headers=pr.headers,
                                final_url=response_final_url(pr, url),
                                source_url=link,
                                sent_if_range=True,
                                has_local_bytes=True,
                                legacy_partial=legacy_partial,
                            )
                    else:
                        bind_or_verify(
                            stored_validator,
                            status=response.status_code,
                            headers=response.headers,
                            final_url=final_url,
                            source_url=link,
                            sent_if_range=sent_if_range,
                            has_local_bytes=True,
                            legacy_partial=legacy_partial,
                        )
                total = offset
            else:
                if response.status_code not in (200, 206):
                    raise IOError(f"Unexpected HTTP {response.status_code} at byte {offset}")
                active_validator = bind_or_verify(
                    stored_validator,
                    allow_staged_full_body=bool(stored_total),
                    status=response.status_code,
                    headers=response.headers,
                    final_url=final_url,
                    source_url=link,
                    sent_if_range=sent_if_range,
                    has_local_bytes=bool(offset > 0),
                    legacy_partial=legacy_partial,
                )
                original_offset = offset
                write_offset, total = session_response_plan(
                    response.status_code, response.headers, original_offset,
                    expected_total=stored_total,
                    allow_wildcard=active_validator.verified,
                )
                total = total or stored_total
                replacing = bool(original_offset > 0 and write_offset == 0)
                if replacing:
                    # Stream full-body HTTP 200 fallback into a sibling temp file so
                    # the existing partial and marker stay intact on failure.
                    with staged_replacement(task.filepath, task.output_id, original_stamp) as (output, commit):
                        last = time.monotonic()
                        done = 0
                        for chunk in response.iter_content(chunk_size=self.chunk_size):
                            done = write_staged_chunk(output, chunk, done, total)
                            now = time.monotonic()
                            if now - last >= 1:
                                progress = f"{done / total:.1%}" if total else f"{done} bytes"
                                with self.lock:
                                    print(f"{task.filename}: {progress}", flush=True)
                                last = now
                        raw_cl = get_header(response.headers, "Content-Length")
                        has_cl = (
                            (not encoded_body(response.headers))
                            and raw_cl is not None
                            and str(raw_cl).strip() != ""
                        )
                        mismatch_cls = RemoteFileChanged if not has_cl else IOError
                        size, new_output_id = commit(
                            total, min_size=original_offset, size_mismatch_cls=mismatch_cls
                        )
                        task.output_id = new_output_id
                else:
                    # Persist validator synchronously before opening the output file for write.
                    _write_marker(active_validator, total)
                    with open_destination(task.filepath, task.output_id, original_stamp, write_offset) as output:
                        last = time.monotonic()
                        done = write_offset
                        for chunk in response.iter_content(chunk_size=self.chunk_size):
                            output.write(chunk)
                            done += len(chunk)
                            now = time.monotonic()
                            if now - last >= 1:
                                progress = f"{done / total:.1%}" if total else f"{done} bytes"
                                with self.lock:
                                    print(f"{task.filename}: {progress}", flush=True)
                                last = now
                    size = check_size(task.filepath, total)
        if response.status_code == 416:
            require_destination(task.filepath, task.output_id, original_stamp)
            size = check_size(task.filepath, total)
        marker.unlink()
        sync_parent_dir(str(marker))
        with self.lock:
            print(f"Downloaded {task.filename} ({size} bytes)")
        return True

    def run(self):
        completed = 0
        eligible = []
        # Eligibility is decided before submitting work: unsupported lines do
        # not launch a browser and never block valid lines from running.
        # Messages contain no URL.
        for link in self.links:
            try:
                cli_provider(link, registry=self.registry)
            except ProviderError as exc:
                print(f"Failed: {exc}", file=sys.stderr)
                continue
            eligible.append(link)
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                futures = {executor.submit(self.download_file, link): link
                           for link in eligible}
                for future in concurrent.futures.as_completed(futures):
                    try:
                        if future.result():
                            completed += 1
                    except (ProviderError, RedirectError, RemoteFileChanged, DestinationChanged) as exc:
                        print(f"Failed: {exc}", file=sys.stderr)
                    except Exception as exc:
                        name = filename_from_link(futures[future])
                        detail = "Download failed."
                        if isinstance(exc, OSError):
                            raw = str(exc).strip()
                            safe = redact_sensitive_text(raw)
                            if safe and safe == raw:
                                detail = safe
                        if len(detail) > 160:
                            detail = detail[:160].rstrip() + "..."
                        print(f"Failed {name}: {detail}", file=sys.stderr)
        finally:
            self.solver.stop()
            self.dl_session.close()
        print(f"Completed {completed}/{len(self.links)}")
        return 0 if completed == len(self.links) else 1


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "link.txt"
    sys.exit(DownloadManager(path, max_workers=4).run())
