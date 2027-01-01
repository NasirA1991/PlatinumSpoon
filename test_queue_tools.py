"""Offline queue recovery and staged reorder regression checks."""
import json
from pathlib import Path
from unittest.mock import patch

from test_queue_filters_ui import add_task, app, window


def test_order_undo_apply_and_cancel():
    win = window()
    a, b, c = [add_task(win, f"{n}.bin", "one" if n < 2 else "two", "Queued") for n in range(3)]
    a.tree_item.setCheckState(1, app.Qt.CheckState.Checked)
    c.status = "Downloading"
    win.queue_search_input.setText("0.bin")
    before = [t.filepath for t in win.tasks]

    def reorder(dialog):
        tree = dialog.tree
        assert tree.topLevelItemCount() == 2
        tree.setCurrentItem(tree.topLevelItem(0).child(0))
        dialog.move("bottom")
        assert dialog.ordered_tasks(win.tasks) == [b, a, c]
        dialog.undo()
        assert dialog.ordered_tasks(win.tasks) == [a, b, c]
        dialog.move("down")
        tree.setCurrentItem(tree.topLevelItem(1))
        dialog.move("top")
        assert dialog.ordered_tasks(win.tasks) == [c, b, a]
        assert dialog.ordered_tasks([a, b]) is None
        return 1

    with patch.object(app.QueueManager, "exec", reorder):
        win.manage_queue()
    assert win.tasks == [c, b, a]
    assert win.settings["arrange_by"] == "None"
    assert c.status == "Downloading" and win.get_selected_tasks() == [a]
    assert before == [t.filepath for t in (a, b, c)]
    with patch.object(app.QueueManager, "exec", return_value=0):
        win.manage_queue()
    assert win.tasks == [c, b, a]


def test_recover_rows_and_snapshot():
    win = window()
    tasks = [add_task(win, f"{i}.zip", "demo", "Downloading") for i in range(3)]
    tasks[0]._dl_url = "private-session-value"
    tasks[1]._dl_cookies = {"token": "private-session-value"}
    path = Path(app.get_history_path())
    app.save_history(tasks)
    original = path.read_text()
    assert "private-session-value" not in original + Path(str(path) + ".recovery").read_text()
    rows = json.loads(original)
    for bad in (None, {}, dict(rows[1], filename="../bad"), dict(rows[1], total_bytes=[]),
                dict(rows[1], added_at=1e80), dict(rows[1], progress=float("nan"))):
        path.write_text(json.dumps([rows[0], bad, rows[2]]))
        messages = []
        restored = app.load_history(messages.append)
        assert [t.uid for t in restored] == [tasks[0].uid, tasks[2].uid]
        assert all(t.status == "Paused" for t in restored)
        assert messages and "Skipped 1" in messages[0]
    path.write_text(original[:20])
    assert [t.uid for t in app.load_history()] == [t.uid for t in tasks]
    app.save_history([])
    assert app.load_history() == [] and json.loads(Path(str(path) + ".recovery").read_text()) == []


if __name__ == "__main__":
    for test in (test_order_undo_apply_and_cancel, test_recover_rows_and_snapshot):
        test()
        print("ok", test.__name__)
