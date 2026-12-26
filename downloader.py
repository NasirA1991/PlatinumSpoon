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
from providers import filename_from_link
from segmented import content_range_total
from transfer import check_size, reserve_destination, response_plan
from user_stats import atomic_write_json


class DownloadManager:
    def __init__(self, links_file, max_workers=3, chunk_size=65536):
        self.max_workers = max_workers
        self.chunk_size = chunk_size
        self.solver = TurnstileSolver()
        self.dl_session = curl_requests.Session(impersonate="chrome")
        self.lock = threading.Lock()
        with open(links_file, encoding="utf-8-sig") as f:
            self.links = list(dict.fromkeys(line.strip() for line in f if line.strip()))

    def download_file(self, link):
        result = self.solver.get_direct_link(link)
        url = result.get("direct_url")
        if not url:
            raise IOError("Could not resolve link")
        headers = {}
        if result.get("user_agent"):
            headers["User-Agent"] = result["user_agent"]
        cookies = result.get("cookies", {})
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
        with contextlib.closing(self.dl_session.get(
                url, stream=True, headers=headers, cookies=cookies, timeout=60)) as response:
            if (response.status_code == 416 and offset and
                    content_range_total(response.headers.get("content-range")) == offset):
                total = offset
            else:
                offset, total = response_plan(response.status_code, response.headers, offset)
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
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                futures = {executor.submit(self.download_file, link): link for link in self.links}
                for future in concurrent.futures.as_completed(futures):
                    try:
                        if future.result():
                            completed += 1
                    except Exception as exc:
                        name = filename_from_link(futures[future])
                        print(f"Failed {name}: {exc}", file=sys.stderr)
        finally:
            self.solver.stop()
            self.dl_session.close()
        print(f"Completed {completed}/{len(self.links)}")
        return 0 if completed == len(self.links) else 1


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "link.txt"
    sys.exit(DownloadManager(path, max_workers=4).run())
