"""Offline private paste scanner checks. No real pastes, cookies or browser profiles."""
import asyncio
import json
import os
import tempfile
from unittest.mock import patch

home = tempfile.TemporaryDirectory()
os.environ.update(QT_QPA_PLATFORM="offscreen", HOME=home.name, USERPROFILE=home.name)

import platinumspoon as app
import paste_page

URL = "https://paste.fitgirl-repacks.site/?0123456789abcdef#synthetic"
LINK = "https://datanodes.to/example"


class Browser:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    def read_isolated_page(self, url, reader, interrupted):
        self.calls.append(url)

        async def evaluate(script):
            assert "#synthetic" not in script
            answer = next(self.responses)
            if isinstance(answer, Exception):
                raise answer
            return answer

        return asyncio.run(reader(evaluate))


def scan(url, browser):
    found, failed = [], []
    worker = app.WebpageLinkScraperThread(url, browser=browser)
    worker.links_found.connect(found.extend)
    worker.scrape_failed.connect(failed.append)
    with patch.object(app.curl_requests, "Session") as http:
        worker.run()
        http.assert_not_called()
    assert worker.target_url is None
    return found, failed


def test_delayed_body_filtering_and_order():
    archive = "https://files.example.invalid/set.zip"
    browser = Browser("", json.dumps("\n".join([LINK, "https://example.invalid/about", archive, LINK])))
    assert scan(URL, browser) == ([LINK], [])
    assert browser.calls == [URL]


def test_no_key_or_unsafe_origin():
    browser = Browser()
    for url in (URL.split("#")[0], URL.replace("https:", "http:"),
                URL.replace("://", "://guest@"), URL.replace("/?", "/other?")):
        links, errors = scan(url, browser)
        assert not links and len(errors) == 1 and "synthetic" not in errors[0]
    assert paste_page.scan_paste(URL.replace(".site/", ".site.example/"), browser, lambda: False) is None
    assert browser.calls == []


def test_browser_errors_are_private():
    for result in ("password", "redirect", "error", TimeoutError(URL), ValueError(URL)):
        links, errors = scan(URL, Browser(result))
        assert not links and len(errors) == 1
        assert "synthetic" not in errors[0] and "0123456789abcdef" not in errors[0]


def test_cancel_and_empty_paste():
    assert paste_page.scan_paste(URL, Browser(), lambda: True) == []
    assert scan(URL, Browser(json.dumps("No links here"))) == ([], [])


def test_paste_queues_registered_hosts_once():
    from PyQt6.QtTest import QTest
    qt = app.QApplication.instance() or app.QApplication([])
    win = app.MainWindow()
    win.manager_timer.stop()
    win.sched_timer.stop()
    win.timer.stop()
    links = ["https://fuckingfast.co/a#fixture.part1.rar", LINK,
             "https://bzzhr.to/x", "https://filekeeper.net/y",
             "https://fileditchfiles.st/a", "https://filesyard.com/x",
             "https://disk.yandex.com/d/abc", "https://gofile.io/download/web/abc/demo.zip"]
    content = json.dumps("\n".join(links + [LINK, "https://example.invalid/archive.zip"]))
    browser = Browser(content, content)
    win.text_links.setPlainText("existing input")
    try:
        with patch.object(win.turnstile_solver, "read_isolated_page", browser.read_isolated_page):
            for _ in range(2):
                qt.clipboard().setText(URL)
                win.paste_from_clipboard()
                for _ in range(150):
                    QTest.qWait(10)
                    if win.scraper_thread is None:
                        break
                assert win.scraper_thread is None and win.scan_webpage_btn.isEnabled()
                assert [task.link for task in win.tasks] == links, [task.link for task in win.tasks]
                assert all(task.status == "Queued" for task in win.tasks)
                assert "synthetic" not in json.dumps([task.to_dict() for task in win.tasks])
                assert win.text_links.toPlainText() == "existing input"
        with patch.object(win, "_read_shared_folders") as read:
            win._queue_paste_links(["https://gofile.io/d/fixture"])
            assert read.call_args.kwargs["preserve_input"]
    finally:
        win.close()


if __name__ == "__main__":
    for test in (test_delayed_body_filtering_and_order, test_no_key_or_unsafe_origin,
                 test_browser_errors_are_private, test_cancel_and_empty_paste,
                 test_paste_queues_registered_hosts_once):
        test()
        print("ok", test.__name__)
