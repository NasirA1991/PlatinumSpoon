"""Gofile listing and real Qt queue integration, with no network access."""
import json
import os
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

_home = tempfile.TemporaryDirectory()
os.environ.update(HOME=_home.name, USERPROFILE=_home.name, QT_QPA_PLATFORM="offscreen")

import platinumspoon as app
from host_providers import (GOFILE, FileUnavailable, OperationCancelled,
                            TransientProviderError, WorkerContext)
from test_provider_behavior_browser import FlowRunnerService, ScriptedPage

qt = app.QApplication.instance() or app.QApplication([])
SHARE = "https://gofile.io/d/demoShare"


def file(name, uid):
    return {"type": "file", "name": name, "id": uid, "size": 1024,
            "link": "https://storage.gofile.io/download/web/" + uid + "/sample?temporary=demo"}


def folder(children, count=None):
    return {"type": "folder", "name": "Demo", "children": children,
            "childrenCount": len(children) if count is None else count}


class Page(ScriptedPage):
    def __init__(self, pages):
        super().__init__([("accountToken=", '{"token":true,"signer":true}')],
                         cookies={"accountToken": "demo-secret"})
        self.pages = pages
        self.requests = []

    def evaluate(self, script, **kwargs):
        if "api.gofile.io" in script:
            code = json.loads(script.split("const code = ")[1].split(";")[0])
            number = int(script.split("?page=")[1].split("&")[0])
            self.requests.append((code, number))
            return {"status": 200, "body": {"status": "ok", "data": self.pages[code, number]}}
        return super().evaluate(script, **kwargs)


def sample():
    return Page({
        ("demoShare", 1): folder({"a": file("Demo.part01.rar", "one"),
                                  "b": file("Demo.part02.rar", "two")}, 4),
        ("demoShare", 2): folder({"no": {"canAccess": False, "type": "file"},
                                  "sub": {"name": "Docs", "type": "folder", "code": "nested"}}, 4),
        ("nested", 1): folder({"manual": file("manual.pdf", "manual"),
                               "loop": {"name": "Back", "type": "folder", "code": "demoShare"}}),
    })


def context(page):
    return WorkerContext(browser=FlowRunnerService(page), should_cancel=lambda: False)


def test_nested_listing_pagination_and_fresh_resolution():
    page = sample()
    title, files, skipped = GOFILE.list_files(SHARE, context(page))
    assert title == "Demo" and skipped == 1
    assert [f.folder + f.name for f in files] == ["Demo.part01.rar", "Demo.part02.rar", "Docs/manual.pdf"]
    assert page.requests == [("demoShare", 1), ("demoShare", 2), ("nested", 1)]
    assert "temporary" not in repr(files) and "demo-secret" not in repr(files)
    assert len({f.link for f in files}) == 3
    assert not GOFILE.can_list_files(files[0].link)
    page.pages["nested", 1]["children"]["manual"]["link"] = "https://storage.gofile.io/fresh"
    result = GOFILE.resolve(files[2].link, context(page))
    assert result.url.endswith("/fresh") and result.cookies["accountToken"] == "demo-secret"
    page.pages["nested", 1] = folder({"changed": file("manual.pdf", "replacement")})
    try:
        GOFILE.resolve(files[2].link, context(page))
    except FileUnavailable:
        pass
    else:
        raise AssertionError("must never substitute another file with the same name")


def test_partial_folder_and_cancellation():
    page = sample()
    page.pages["demoShare", 2] = page.pages["demoShare", 1]
    try:
        GOFILE.list_files(SHARE, context(page))
    except TransientProviderError:
        pass
    else:
        raise AssertionError("repeated page silently truncated listing")
    page = sample()
    ctx = WorkerContext(browser=FlowRunnerService(page), should_cancel=lambda: bool(page.requests))
    try:
        GOFILE.list_files(SHARE, ctx)
    except OperationCancelled:
        assert len(page.requests) == 1
    else:
        raise AssertionError("continued listing after cancellation")


def test_picker_checks_final_batch_names():
    rows = [(str(i), f"set.part{i:02}.rar", 1024, "Sub/" if i == 3 else "")
            for i in (1, 2, 3)]
    dialog = app.FolderSelectionDialog(rows + [("4", rows[0][1], 1024, "Sub/")], "Batch", 0, None)
    assert "Duplicate" in dialog.part_warning.text()
    dialog.files.topLevelItem(3).setCheckState(0, app.Qt.CheckState.Unchecked)
    assert not dialog.part_warning.text()
    dialog.files.topLevelItem(1).setCheckState(0, app.Qt.CheckState.Unchecked)
    assert "part02" in dialog.part_warning.text()
    dialog.deleteLater()


def test_picker_batch_history_and_extraction():
    win = app.MainWindow()
    for timer in (win.timer, win.sched_timer, win.manager_timer):
        timer.stop()
    win.dir_input.setText(_home.name)
    win.turnstile_solver = FlowRunnerService(sample())
    win.text_links.setPlainText(SHARE + "\n" + SHARE)
    seen = []

    def choose(dialog):
        dialog.select_all(app.Qt.CheckState.Unchecked)
        seen.append((len(dialog.rows), dialog.add.isEnabled()))
        dialog.select_all(app.Qt.CheckState.Checked)
        dialog.files.topLevelItem(2).setCheckState(0, app.Qt.CheckState.Unchecked)
        seen.append((len(dialog.selected_rows()), dialog.add.isEnabled()))
        return 1

    with patch.object(app.FolderSelectionDialog, "exec", choose):
        win.add_links()
        limit = time.monotonic() + 5
        while win._folder_cancel is not None and time.monotonic() < limit:
            qt.processEvents()
            time.sleep(0.005)
    assert seen == [(3, False), (2, True)], seen
    assert win.add_btn.isEnabled() and not win.text_links.toPlainText()
    assert len(win.tasks) == 2 and win.tree.topLevelItemCount() == 1
    assert [t.filename for t in win.tasks] == ["Demo.part01.rar", "Demo.part02.rar"]
    assert all(t.folder_name == "Demo" and t.total_bytes == 1024 for t in win.tasks)
    saved = json.dumps([t.to_dict() for t in win.tasks])
    assert "demo-secret" not in saved and "temporary" not in saved
    restored = app.DownloadTask.from_dict(json.loads(saved)[1])
    assert restored.filename == "Demo.part02.rar"
    assert "/two/" in GOFILE.resolve(restored.link, context(sample())).url
    win._queue_files([(t.link, t.filename, t.total_bytes, "") for t in win.tasks], _home.name, "Demo")
    assert len(win.tasks) == 2
    Path(win.tasks[0].save_dir).mkdir()
    for task in win.tasks:
        Path(task.filepath).write_bytes(b"x" * 1024)
    win.tasks[0].status = "Completed"
    with patch.object(app.threading, "Thread") as thread:
        win.check_extraction()
        assert not thread.called
        win.tasks[1].status = "Completed"
        win.check_extraction()
        thread.assert_called_once_with(target=win.extract_folder, args=(win.tasks,), daemon=True)
        thread.return_value.start.assert_called_once()
    win.deleteLater()


if __name__ == "__main__":
    for name, test in sorted(globals().copy().items()):
        if name.startswith("test_"):
            test()
            print("ok", name)
