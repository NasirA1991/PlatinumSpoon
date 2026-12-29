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
from segmented import content_range_total
from transfer import (
    check_size, redact_sensitive_text, reserve_destination, session_response_plan,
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
        if marker.is_file():
            saved = json.loads(marker.read_text(encoding="utf-8"))
            path = saved["filename"]
            if path != os.path.basename(path) or path in ("", ".", ".."):
                raise ValueError("Invalid resume filename")
            task.filepath = task.filename = path
            task.output_id = saved["output_id"]
        reserve_destination(task)
        atomic_write_json(marker, {"filename": task.filename, "output_id": task.output_id})
        offset = os.path.getsize(task.filepath)
        if offset:
            headers["Range"] = f"bytes={offset}-"
        response = self._get_following_safe_redirects(url, headers=headers, cookies=cookies)
        if offset and response.status_code == 416 and not response.headers.get("content-range"):
            response.close()
            # Keep the rejected file. Point the marker at the exclusive new
            # destination before a second request can write a single byte.
            reserve_destination(task, fresh=True)
            atomic_write_json(marker, {"filename": task.filename, "output_id": task.output_id})
            offset = 0
            headers.pop("Range")
            response = self._get_following_safe_redirects(url, headers=headers, cookies=cookies)
        with contextlib.closing(response) as response:
            if (response.status_code == 416 and offset and
                    content_range_total(response.headers.get("content-range")) == offset):
                total = offset
            else:
                offset, total = session_response_plan(response.status_code, response.headers, offset)
                with open(task.filepath, "ab" if offset else "wb") as output:
                    last = time.monotonic()
                    done = offset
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
        marker.unlink()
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
                    except (ProviderError, RedirectError) as exc:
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
