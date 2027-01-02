"""A staged view of queue order. The real queue keeps running until Apply."""
from collections import deque

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
                             QPushButton, QTreeWidgetItem, QVBoxLayout)


class QueueManager(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("Manage Queue")
        self.resize(680, 480)
        layout = QVBoxLayout(self)
        hint = QLabel("All batches are shown, including filtered rows. Drag batches or move files "
                      "within a batch. Applying this order turns off automatic sorting. "
                      "Running downloads continue.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.tree = type(window.tree)()
        self.tree.setHeaderLabels(["Batch / File", "Files"])
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, self.tree.header().ResizeMode.Stretch)
        self.tree.setColumnWidth(1, 70)
        layout.addWidget(self.tree)
        self.original = {t.uid: t.save_dir for t in window.tasks}
        by_item = {id(t.tree_item): t for t in window.tasks}
        for i in range(window.tree.topLevelItemCount()):
            batch = window.tree.topLevelItem(i)
            group = QTreeWidgetItem(self.tree, [batch.text(0), str(batch.childCount())])
            group.setToolTip(0, batch.toolTip(0))
            for j in range(batch.childCount()):
                task = by_item[id(batch.child(j))]
                child = QTreeWidgetItem(group, [task.filename])
                child.setData(0, Qt.ItemDataRole.UserRole, task.uid)
                child.setToolTip(0, task.filename)
        self.tree.expandAll()
        self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self.history = deque(maxlen=100)
        self.previous = self.snapshot()
        self.tree.order_changed.connect(self.record)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        for name, action in (("Top", "top"), ("Up", "up"), ("Down", "down"), ("Bottom", "bottom")):
            button = QPushButton(name)
            button.clicked.connect(lambda checked, move=action: self.move(move))
            controls.addWidget(button)
        self.undo_button = QPushButton("Undo")
        self.undo_button.clicked.connect(self.undo)
        self.undo_button.setEnabled(False)
        QShortcut(QKeySequence.StandardKey.Undo, self, activated=self.undo)
        controls.addWidget(self.undo_button)
        controls.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.apply_button = buttons.addButton("Apply Order", QDialogButtonBox.ButtonRole.AcceptRole)
        self.apply_button.setObjectName("primaryBtn")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        controls.addWidget(buttons)

    def snapshot(self):
        root = self.tree.invisibleRootItem()
        return tuple((g, tuple(g.child(i) for i in range(g.childCount())))
                     for g in (root.child(n) for n in range(root.childCount())))

    def record(self):
        current = self.snapshot()
        if current != self.previous:
            self.history.append(self.previous)
            self.previous = current
            self.undo_button.setEnabled(True)

    def move(self, action):
        item = self.tree.currentItem()
        if item is None:
            return
        parent = item.parent() or self.tree.invisibleRootItem()
        old = parent.indexOfChild(item)
        end = parent.childCount() - 1
        new = {"top": 0, "up": max(0, old - 1),
               "down": min(end, old + 1), "bottom": end}[action]
        if new == old:
            return
        expanded = item.isExpanded()
        parent.insertChild(new, parent.takeChild(old))
        item.setExpanded(expanded)
        self.tree.setCurrentItem(item)
        self.record()

    def undo(self):
        if not self.history:
            return
        current = self.tree.currentItem()
        self.previous = self.history.pop()
        root = self.tree.invisibleRootItem()
        root.takeChildren()
        for group, children in self.previous:
            group.takeChildren()
            group.addChildren(list(children))
            root.addChild(group)
            group.setExpanded(True)
        self.tree.setCurrentItem(current)
        self.undo_button.setEnabled(bool(self.history))

    def ordered_tasks(self, tasks):
        by_uid = {t.uid: t for t in tasks}
        ids = [child.data(0, Qt.ItemDataRole.UserRole)
               for _, children in self.snapshot() for child in children]
        if (len(tasks) != len(ids) or set(ids) != set(by_uid)
                or self.original != {t.uid: t.save_dir for t in tasks}):
            return None
        return [by_uid[uid] for uid in ids]
