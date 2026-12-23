"""
The saved syncs: their folders, how they are synchronised, and how it went last time. Opening one
compares its folders; nothing is copied or deleted until you press Synchronise.
"""
from __future__ import annotations

import os
from typing import List

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFrame, QHBoxLayout, QInputDialog, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from ...core.formatting import human_time
from ...core.transfer_order import ORDERS
from ...services.old_versions import FOLDER, NOWHERE
from ...services.sync.model import MIRROR, NEWEST, TWO_WAY, SyncSetup
from .. import dialogs
from ..columns import manage_columns
from ..views.cells import path_columns

ID_ROLE = Qt.ItemDataRole.UserRole


def how(setup: SyncSetup) -> str:
    """Two lines: the kind of sync, and what happens to files that clash or go."""
    where = {NOWHERE: "Deleted files are gone for good", FOLDER: f"Deleted files go to {setup.old_folder}"}.get(
        setup.old, "Deleted files go to the trash")
    source = setup.folders[setup.source] if setup.folders else ""
    order = f", {ORDERS[setup.order].label.lower()}" if setup.order else ""
    if setup.mode == TWO_WAY:
        return f"Two-way{order}\n" + ("The newest, where both changed" if setup.rule == NEWEST else "Asks where both changed")
    if setup.mode == MIRROR:
        return f"Mirror from {source}{order}\n{where}"
    return f"Update from {source}{order}\nNothing is ever deleted"


class SavedPage(QWidget):
    opened = Signal(str)                          # the id of a saved sync
    back = Signal()
    save_wanted = Signal()                        # save the one that is open

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._there = {}                          # folder -> is it there? (looked up in the background)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        bar = QFrame(self, objectName="UtilityPanel")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 6, 8, 6)
        back = QPushButton("← Back", bar)
        back.clicked.connect(self.back)
        row.addWidget(back)
        text = QLabel("Each one keeps its folders, how it synchronises and what it leaves out. Opening it compares the folders: "
                      "nothing is copied or deleted until you press Synchronise.", bar, objectName="Dim")
        text.setWordWrap(True)
        row.addWidget(text, 1)
        self.save_btn = QPushButton("Save the folders that are open…", bar)
        self.save_btn.clicked.connect(self.save_wanted)
        row.addWidget(self.save_btn)
        v.addWidget(bar)
        self.list = QTreeWidget(self)
        self.list.setRootIsDecorated(False)
        self.list.setHeaderLabels(["Name", "Folders", "How", "Last time"])
        manage_columns(self.list, ctx, "sync_saved", fixed=1, widths={0: 180, 1: 320, 2: 260, 3: 260}, stretch=1)
        path_columns(self.list, (1,))
        self.list.itemActivated.connect(lambda item, _c: self._open(item))
        self.list.currentItemChanged.connect(lambda *_: self._update())
        v.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.setContentsMargins(12, 8, 12, 8)
        self.empty = QLabel("", self, objectName="Dim")
        row.addWidget(self.empty, 1)
        self.delete_btn = QPushButton("Forget", self)
        self.delete_btn.setToolTip("Take it off this list. Your files are not touched")
        self.delete_btn.clicked.connect(self._delete)
        self.rename_btn = QPushButton("Rename…", self)
        self.rename_btn.clicked.connect(self._rename)
        self.open_btn = QPushButton("Open", self)
        self.open_btn.setDefault(True)
        self.open_btn.clicked.connect(lambda: self._open(self.list.currentItem()))
        for b in (self.delete_btn, self.rename_btn, self.open_btn):
            row.addWidget(b)
        v.addLayout(row)

    def refresh(self, select: str = "") -> None:
        select = select or self._id()
        self.list.clear()
        error = QColor(self.ctx.theme.palette.get("ansi_yellow", "#e6a23c"))
        unknown: List[str] = []
        for setup in self.ctx.syncs.syncs:
            missing = [f for f in setup.folders if self._there.get(f) is False]
            unknown += [f for f in setup.folders if f not in self._there]
            folders = "\n".join(f + (" (not there)" if f in missing else "") for f in setup.folders)
            last = setup.last or {}
            when = f"{human_time(last['when'])}\n{last.get('text', '')}" if last.get("when") else "Not yet"
            item = QTreeWidgetItem([setup.name, folders, how(setup), when])
            item.setData(0, ID_ROLE, setup.id)
            item.setData(1, ID_ROLE, bool(missing))
            for column in range(4):
                item.setTextAlignment(column, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
                item.setToolTip(column, item.text(column))
            item.setSizeHint(0, QSize(0, self.fontMetrics().lineSpacing() * max(2, len(setup.folders)) + 12))
            if missing:
                item.setForeground(1, error)
            if last.get("ok") is False:
                item.setForeground(3, error)
            self.list.addTopLevelItem(item)
            if setup.id == select:
                self.list.setCurrentItem(item)
        if self.list.currentItem() is None and self.list.topLevelItemCount():
            self.list.setCurrentItem(self.list.topLevelItem(0))
        self.empty.setText("" if self.ctx.syncs.syncs else "Nothing saved yet")
        self._update()
        if unknown:
            self._look(unknown)

    def _look(self, folders: List[str]) -> None:
        """Which of them are there? Only of this computer's: a server isn't asked for its password here."""
        def work() -> dict:
            return {f: os.path.isdir(f) if self.ctx.vfs.resolve(f).is_local else True for f in folders}

        def done(there: dict) -> None:
            self._there.update(there)
            if not all(there.values()):
                self.refresh()
        self.ctx.runner.submit(work, pool="misc", on_done=done, on_error=lambda exc: None)

    def showEvent(self, event) -> None:
        self._there.clear()                       # (a stick may have been plugged in)
        self.refresh()
        super().showEvent(event)

    def _id(self) -> str:
        item = self.list.currentItem()
        return item.data(0, ID_ROLE) if item is not None else ""

    def _update(self) -> None:
        item = self.list.currentItem()
        for b in (self.delete_btn, self.rename_btn):
            b.setEnabled(item is not None)
        missing = item is not None and bool(item.data(1, ID_ROLE))
        self.open_btn.setEnabled(item is not None and not missing)
        self.open_btn.setToolTip("One of its folders isn't there. Is its drive plugged in?" if missing else "")

    def _open(self, item) -> None:
        if item is not None and not item.data(1, ID_ROLE):
            self.opened.emit(item.data(0, ID_ROLE))

    def _rename(self) -> None:
        setup = self.ctx.syncs.get(self._id())
        if setup is None:
            return
        name, ok = QInputDialog.getText(self, "Rename", "Name of this sync", text=setup.name)
        if ok and name.strip():
            setup.name = name.strip()
            self.ctx.syncs.put(setup)
            self.refresh(setup.id)

    def _delete(self) -> None:
        setup = self.ctx.syncs.get(self._id())
        if setup is not None and dialogs.confirm(self, "Forget this sync", f"Take “{setup.name}” off the list?\n\nNo file is touched, "
                                                 "and its folders are still known if you synchronise them again.", "Forget"):
            self.ctx.syncs.remove(setup.id)
            self.refresh()


def ask_name(parent, setup: SyncSetup) -> str:
    """A name to save it under ("" = never mind)."""
    name, ok = QInputDialog.getText(parent, "Save this sync", "Name", text=setup.title)
    return name.strip() if ok else ""
